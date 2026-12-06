"""
Sonar Crypto - version corrigée

Lancement :
    pip install flask pandas numpy
    export TELEGRAM_TOKEN="123456:ABC..."     (Windows : set TELEGRAM_TOKEN=...)
    export TELEGRAM_CHAT_ID="123456789"
    python sonar.py

Sans token Telegram, les alertes s'affichent simplement dans la console
(pratique pour tester).
"""
import os
import json
import time
import datetime
import urllib.request
import urllib.parse
import urllib.error
from threading import Thread

import numpy as np
import pandas as pd
from flask import Flask

try:
    from zoneinfo import ZoneInfo
    FUSEAU = ZoneInfo("Europe/Paris")
except Exception:          # si le fuseau n'est pas disponible, on n'affiche que l'heure UTC
    FUSEAU = None

# --- CONFIGURATION ---
# Durée d'une bougie : 1m, 5m ou 15m (défaut). Plus c'est court, plus l'alerte est rapide,
# mais plus il y a de faux signaux, et les frais pèsent plus lourd. À tester avec backtest.py :
#   TIMEFRAME=5m python backtest.py --duree 48
TIMEFRAME = os.environ.get("TIMEFRAME", "15m")
BOUGIE_SECONDES = {'1m': 60, '5m': 300, '15m': 900}[TIMEFRAME]   # on scanne 1 fois par bougie close
NB_TOP = 50                      # nombre de cryptos "en hausse" à scanner
VOLUME_MIN_USDT = 10_000_000     # volume échangé minimum sur 24 h (≈ 9 M€)
VIP_WATCHLIST = ['BTCUSDT', 'ETHUSDT', 'ALGOUSDT', 'NEARUSDT',
                 'ZECUSDT', 'SOLUSDT', 'XRPUSDT']
SUFFIXES_EXCLUS = ('UPUSDT', 'DOWNUSDT', 'BULLUSDT', 'BEARUSDT')  # tokens à effet de levier
# Stablecoins : leur prix reste collé à 1 $, un "signal" dessus est du bruit
STABLES = {'USDC', 'FDUSD', 'TUSD', 'USDP', 'USD1', 'RLUSD', 'BUSD', 'DAI', 'USDE', 'XUSD',
           'PYUSD', 'BFUSD', 'USDS', 'UST', 'AEUR', 'EUR', 'EURI', 'EURC', 'GBP', 'USDG', 'U'}
ATR_MIN_PCT = 0.08          # volatilité minimale (ATR en % du prix) : écarte les prix "plats"
AGE_MAX_SECONDES = 180      # on n'envoie pas une alerte périmée (ex. après un redémarrage)

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# Si Binance est bloqué dans ton pays / chez ton hébergeur (erreur 451),
# tu peux tenter : export BINANCE_URL="https://data-api.binance.vision"
BASE_URL = os.environ.get("BINANCE_URL", "https://api.binance.com")
TIMEOUT = 10  # secondes, pour toutes les requêtes réseau

app = Flask(__name__)
derniers_signaux = {}
etat = {"dernier_scan": None, "symboles": 0, "alertes": 0, "erreurs": 0}


@app.route('/')
def home():
    return (f"Sonar en ligne | dernier scan : {etat['dernier_scan']} | "
            f"{etat['symboles']} cryptos | {etat['alertes']} alertes | "
            f"{etat['erreurs']} erreurs")


# ---------------------------------------------------------------- réseau
def http_json(url, data=None):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode())


def envoyer_telegram(message):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("[Telegram non configuré]\n" + message.replace('<b>', '').replace('</b>', ''))
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({
        'chat_id': TELEGRAM_CHAT_ID, 'text': message, 'parse_mode': 'HTML'
    }).encode('utf-8')
    try:
        http_json(url, data)
    except Exception as e:
        etat['erreurs'] += 1
        print(f"⚠️ Envoi Telegram échoué : {e}")


def get_symboles():
    data = http_json(f"{BASE_URL}/api/v3/ticker/24hr")
    paires = [d for d in data
              if d['symbol'].endswith('USDT')
              and not d['symbol'].endswith(SUFFIXES_EXCLUS)
              and d['symbol'][:-4] not in STABLES
              and float(d['quoteVolume']) >= VOLUME_MIN_USDT]   # filtre de liquidité
    top = sorted(paires, key=lambda x: float(x['priceChangePercent']), reverse=True)[:NB_TOP]
    return sorted(set([d['symbol'] for d in top] + VIP_WATCHLIST))


def fetch_klines(symbol, limit=100, start=None, end=None):
    params = {'symbol': symbol, 'interval': TIMEFRAME, 'limit': limit}
    if start is not None:
        params['startTime'] = int(start)
    if end is not None:
        params['endTime'] = int(end)
    data = http_json(f"{BASE_URL}/api/v3/klines?" + urllib.parse.urlencode(params))
    df = pd.DataFrame(data, columns=['time', 'open', 'high', 'low', 'close', 'volume',
                                     'ct', 'qav', 'nt', 'tb', 'tq', 'i'])
    for col in ['open', 'high', 'low', 'close', 'volume', 'ct']:
        df[col] = pd.to_numeric(df[col])
    df['time'] = pd.to_datetime(df['time'], unit='ms')
    return df


# ------------------------------------------------------------- indicateurs
def ajouter_indicateurs(df):
    """Calcule les indicateurs et marque, pour CHAQUE bougie, si elle déclenche un signal.
    La même fonction sert au scanner et au backtest : ce qu'on teste est exactement ce qu'on utilise."""
    df = df.copy()
    df['ema9'] = df['close'].ewm(span=9, adjust=False).mean()
    df['ema21'] = df['close'].ewm(span=21, adjust=False).mean()

    delta = df['close'].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    perte = -delta.clip(upper=0).ewm(alpha=1 / 14, adjust=False).mean()
    df['rsi'] = 100 - (100 / (1 + gain / perte))

    exp12 = df['close'].ewm(span=12, adjust=False).mean()
    exp26 = df['close'].ewm(span=26, adjust=False).mean()
    df['macd'] = exp12 - exp26
    df['signal'] = df['macd'].ewm(span=9, adjust=False).mean()

    prev_close = df['close'].shift(1)
    tr = np.maximum(df['high'] - df['low'],
                    np.maximum((df['high'] - prev_close).abs(), (df['low'] - prev_close).abs()))
    df['atr'] = tr.rolling(14).mean()
    df['atr_pct'] = df['atr'] / df['close'] * 100

    # volume comparé à la moyenne des 20 bougies PRÉCÉDENTES (sans la bougie en cours)
    df['vol_ratio'] = df['volume'] / df['volume'].shift(1).rolling(20).mean()

    croisement = (df['macd'] > df['signal']) & (df['macd'].shift(1) <= df['signal'].shift(1))
    assez_volatil = df['atr_pct'] >= ATR_MIN_PCT
    df['sig_tendance'] = (df['ema9'] > df['ema21']) & (df['rsi'] > 50) & croisement & assez_volatil
    df['sig_volume'] = (df['vol_ratio'] > 4.0) & (df['close'] > df['open']) & assez_volatil
    df['stop'] = df['close'] - 2 * df['atr']
    return df


# ----------------------------------------------------------------- scanner
def taux_eur():
    """Combien d'USDT vaut 1 € (pour afficher les montants en euros). None si indisponible."""
    try:
        return float(http_json(f"{BASE_URL}/api/v3/ticker/price?symbol=EURUSDT")['price'])
    except Exception:
        return None


def formater_message(symbole, last, volume, eur):
    titre = "🚨 URGENCE VOLUME" if volume else "🟢 SIGNAL TENDANCE"
    prix, stop = last['close'], last['stop']

    def en_eur(x):
        return f" (≈ {x / eur:.4f} €)" if eur else ""

    cloture = last['time'] + datetime.timedelta(seconds=BOUGIE_SECONDES)  # 'time' = ouverture
    heure = f"{cloture:%H:%M} UTC"
    if FUSEAU:
        heure += f" ({cloture.tz_localize('UTC').tz_convert(FUSEAU):%H:%M} Paris)"
    return (
        f"{titre} : <b>{symbole}</b>\n\n"
        f"💰 Prix : {prix:.4f} USDT{en_eur(prix)}\n"
        f"🛑 Stop-loss : {stop:.4f} USDT{en_eur(stop)} ({(stop / prix - 1) * 100:.1f} %)\n"
        f"📊 RSI : {last['rsi']:.1f}\n"
        f"🔊 Volume : {last['vol_ratio']:.1f}x la moyenne\n"
        f"🕒 Bougie close à {heure}"
    )


def scanner_une_fois():
    symboles = get_symboles()
    etat['symboles'] = len(symboles)
    print(f"{datetime.datetime.now():%H:%M:%S} - scan de {len(symboles)} cryptos...")
    maintenant_ms = time.time() * 1000
    eur = taux_eur()

    for symbole in symboles:
        try:
            df = fetch_klines(symbole, limit=100)
            df = df[df['ct'] < maintenant_ms]          # on retire la bougie encore en cours
            if len(df) < 50:
                continue
            df = ajouter_indicateurs(df)
            last = df.iloc[-1]                          # dernière bougie CLOSE
            if maintenant_ms - last['ct'] > AGE_MAX_SECONDES * 1000:
                continue                                # bougie trop ancienne : alerte périmée
            volume = bool(last['sig_volume'])
            if not (volume or bool(last['sig_tendance'])):
                continue

            maintenant = datetime.datetime.now()
            if symbole in derniers_signaux:
                heures = (maintenant - derniers_signaux[symbole]).total_seconds() / 3600
                if heures < (0.5 if volume else 1.0):
                    continue
            derniers_signaux[symbole] = maintenant
            etat['alertes'] += 1

            envoyer_telegram(formater_message(symbole, last, volume, eur))
        except urllib.error.HTTPError as e:
            etat['erreurs'] += 1
            if e.code == 451:
                print("⛔ Erreur 451 : Binance bloque cette adresse (pays ou hébergeur).")
            elif e.code in (418, 429):
                print("⏳ Binance limite le débit (trop de requêtes). Pause 60 s.")
                time.sleep(60)
            else:
                print(f"⚠️ {symbole} : erreur HTTP {e.code}")
        except Exception as e:
            etat['erreurs'] += 1
            print(f"⚠️ {symbole} : {type(e).__name__} {e}")
        time.sleep(0.1)  # reste poli avec l'API


def attendre_prochaine_bougie():
    maintenant = time.time()
    prochaine = (maintenant // BOUGIE_SECONDES + 1) * BOUGIE_SECONDES + 5  # +5 s de marge
    time.sleep(max(1, prochaine - maintenant))


def boucle():
    print(f"📡 Sonar démarré (1 scan par bougie de {TIMEFRAME}, sur bougies closes).")
    while True:
        try:
            scanner_une_fois()
            etat['dernier_scan'] = datetime.datetime.now().strftime('%H:%M:%S')
        except urllib.error.HTTPError as e:
            etat['erreurs'] += 1
            print("⛔ Erreur 451 : Binance bloque cette adresse." if e.code == 451
                  else f"⚠️ Erreur HTTP {e.code} sur la liste des cryptos")
        except Exception as e:
            etat['erreurs'] += 1
            print(f"⚠️ Erreur de scan : {type(e).__name__} {e}")
        attendre_prochaine_bougie()


if __name__ == "__main__":
    Thread(target=boucle, daemon=True).start()
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)
