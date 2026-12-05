from flask import Flask
import urllib.request
import urllib.parse
import json
import pandas as pd
import numpy as np
import datetime
import time
from threading import Thread
import os

app = Flask(__name__)

# --- CONFIGURATION ---
TIMEFRAME = '15m' 
SCAN_INTERVAL = 60 

# ⚠️ TA LISTE VIP (Toujours scannée, peu importe le marché)
VIP_WATCHLIST = ['BTCUSDT', 'ETHUSDT', 'ALGOUSDT', 'NEARUSDT', 'ZECUSDT', 'SOLUSDT', 'XRPUSDT']

# ⚠️ REMPLACE CES LIGNES PAR TES VRAIS CODES TELEGRAM ⚠️
TELEGRAM_TOKEN = "8815500753:AAFc-MfHd8eyf4zVmtYyz35cQg4A3xEezWc"
TELEGRAM_CHAT_ID = "9074323021"
derniers_signaux = {}

@app.route('/')
def home():
    return "Sonar Global Crypto + VIP est en ligne !"

def send_telegram_alert(message):
    if "TON_TOKEN" in TELEGRAM_TOKEN: return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({'chat_id': TELEGRAM_CHAT_ID, 'text': message}).encode('utf-8')
    try:
        req = urllib.request.Request(url, data=data)
        urllib.request.urlopen(req)
    except: pass

def get_top_cryptos():
    url = "https://api.binance.com/api/v3/ticker/24hr"
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req) as response:
        data = json.loads(response.read().decode())
    
    usdt_pairs = [d for d in data if d['symbol'].endswith('USDT')]
    top_movers = sorted(usdt_pairs, key=lambda x: float(x['priceChangePercent']), reverse=True)[:50]
    
    top_symbols = [item['symbol'] for item in top_movers]
    
    # On fusionne le Top 50 avec ta Watchlist VIP (sans doublons)
    tous_les_symbols = list(set(top_symbols + VIP_WATCHLIST))
    return tous_les_symbols

def fetch_binance_data(symbol):
    url = f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={TIMEFRAME}&limit=100"
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req) as response:
        data = json.loads(response.read().decode())
    df = pd.DataFrame(data, columns=['time','open','high','low','close','volume','ct','qav','nt','tb','tq','i'])
    for col in ['open','high','low','close','volume']: df[col] = pd.to_numeric(df[col])
    return df

def check_signal(df):
    df['ema9'] = df['close'].ewm(span=9, adjust=False).mean()
    df['ema21'] = df['close'].ewm(span=21, adjust=False).mean()
    
    delta = df['close'].diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = -delta.clip(upper=0).ewm(alpha=1/14, adjust=False).mean()
    df['rsi'] = 100 - (100 / (1 + (gain / loss)))
    
    exp12 = df['close'].ewm(span=12, adjust=False).mean()
    exp26 = df['close'].ewm(span=26, adjust=False).mean()
    df['macd'] = exp12 - exp26
    df['signal'] = df['macd'].ewm(span=9, adjust=False).mean()
    
    df['tr'] = np.maximum((df['high'] - df['low']), 
                          np.maximum(abs(df['high'] - df['close'].shift(1)), 
                                     abs(df['low'] - df['close'].shift(1))))
    df['atr'] = df['tr'].rolling(14).mean()
    
    df['vol_ratio'] = df['volume'] / df['volume'].rolling(20).mean()
    
    last = df.iloc[-1]
    prev = df.iloc[-2]
    
    tendance_haussiere = last['ema9'] > last['ema21']
    rsi_ok = last['rsi'] > 50
    macd_croise = (last['macd'] > last['signal']) and (prev['macd'] <= prev['signal'])
    signal_classique = tendance_haussiere and rsi_ok and macd_croise
    
    volume_explosif = (last['vol_ratio'] > 4.0) and (last['close'] > last['open'])
    
    if signal_classique or volume_explosif:
        stop_loss = last['close'] - (2 * last['atr'])
        type_alerte = "🚨 URGENCE VOLUME" if volume_explosif else "🟢 SIGNAL TENDANCE"
        return True, {
            'type': type_alerte, 'price': last['close'], 'stop_loss': stop_loss, 
            'rsi': last['rsi'], 'vol_ratio': last['vol_ratio']
        }
    return False, None

def sonar_loop():
    print("📡 Sonar Global + VIP démarré.")
    while True:
        try:
            symbols_a_scanner = get_top_cryptos()
            print(f"Scan de {len(symbols_a_scanner)} cryptos (Top 50 + VIP)...")
            
            for symbol in symbols_a_scanner:
                try:
                    df = fetch_binance_data(symbol)
                    if len(df) < 50: continue
                    has_signal, data = check_signal(df)
                    
                    if has_signal:
                        maintenant = datetime.datetime.now()
                        if symbol in derniers_signaux:
                            temps_ecoule = (maintenant - derniers_signaux[symbol]).total_seconds() / 3600
                            cooldown = 0.5 if "VOLUME" in data['type'] else 1.0
                            if temps_ecoule < cooldown: continue 
                        
                        derniers_signaux[symbol] = maintenant
                        heure = maintenant.strftime('%H:%M:%S')
                        
                        msg = (
                            f"{data['type']} : **{symbol}**\n\n"
                            f"💰 Prix : {data['price']:.4f} $\n"
                            f"🛑 Stop-Loss : {data['stop_loss']:.4f} $\n"
                            f"📊 RSI : {data['rsi']:.1f}\n"
                            f"🔊 Volume : {data['vol_ratio']:.1f}x\n"
                            f"🕒 {heure}"
                        )
                        send_telegram_alert(msg)
                except: pass
                
            time.sleep(SCAN_INTERVAL)
        except Exception as e:
            print(f"Erreur: {e}")
            time.sleep(10)

Thread(target=sonar_loop, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)
