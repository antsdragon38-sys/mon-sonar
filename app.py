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
SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'NEARUSDT', 'ZECUSDT', 'ALGOUSDT', 'LINKUSDT', 'XRPUSDT', 'AAVEUSDT', 'PENDLEUSDT', 'HYPEUSDT']
TIMEFRAME = '15m' 
SCAN_INTERVAL = 30 

# ⚠️ REMPLACE CES LIGNES PAR TES VRAIS CODES TELEGRAM ⚠️
TELEGRAM_TOKEN = "8815500753:AAFc-MfHd8eyf4zVmtYyz35cQg4A3xEezWc"
TELEGRAM_CHAT_ID = "9074323021"

derniers_signaux = {}

@app.route('/')
def home():
    return "Sonar Crypto est en ligne et scanne le marché !"

def send_telegram_alert(message):
    if "TON_TOKEN" in TELEGRAM_TOKEN: return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({'chat_id': TELEGRAM_CHAT_ID, 'text': message}).encode('utf-8')
    try:
        req = urllib.request.Request(url, data=data)
        urllib.request.urlopen(req)
    except: pass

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
    df['tr'] = np.maximum((df['high'] - df['low']), np.maximum(abs(df['high'] - df['close'].shift(1)), abs(df['low'] - df['close'].shift(1))))
    df['atr'] = df['tr'].rolling(14).mean()
    df['vol_ratio'] = df['volume'] / df['volume'].rolling(20).mean()
    
    last = df.iloc[-1]
    prev = df.iloc[-2]
    
    if (last['ema9'] > last['ema21']) and (last['rsi'] > 50) and (last['macd'] > last['signal']) and (prev['macd'] <= prev['signal']):
        stop_loss = last['close'] - (2 * last['atr'])
        return True, {'price': last['close'], 'stop_loss': stop_loss, 'rsi': last['rsi'], 'vol_ratio': last['vol_ratio']}
    return False, None

def sonar_loop():
    while True:
        for symbol in SYMBOLS:
            try:
                df = fetch_binance_data(symbol)
                if len(df) < 50: continue
                has_signal, data = check_signal(df)
                if has_signal:
                    maintenant = datetime.datetime.now()
                    if symbol in derniers_signaux:
                        temps_ecoule = (maintenant - derniers_signaux[symbol]).total_seconds() / 3600
                        if temps_ecoule < 1: continue 
                    
                    derniers_signaux[symbol] = maintenant
                    heure = maintenant.strftime('%H:%M:%S')
                    msg = f"🚨 **SIGNAL : {symbol}** 🚨\n\n💰 Prix : {data['price']:.4f} $\n🛑 Stop-Loss : {data['stop_loss']:.4f} $\n📊 RSI : {data['rsi']:.1f} | Vol : {data['vol_ratio']:.1f}x\n🕒 {heure}"
                    send_telegram_alert(msg)
            except: pass
        time.sleep(SCAN_INTERVAL)

# Lancement du bot en arrière-plan
Thread(target=sonar_loop, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)
