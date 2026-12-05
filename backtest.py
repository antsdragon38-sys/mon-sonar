"""
Backtest des signaux de sonar.py (mettre les deux fichiers dans le même dossier).

    python backtest.py                      # 90 jours, cryptos par défaut
    python backtest.py --jours 180
    python backtest.py --symboles BTCUSDT ETHUSDT SOLUSDT
    python backtest.py --frais 0.1 --glissement 0.05 --duree 16

Règles simulées (réalistes) :
 - le signal est détecté à la CLÔTURE d'une bougie ;
 - l'achat se fait à l'OUVERTURE de la bougie suivante (on ne peut pas acheter au prix de clôture passé) ;
 - sortie : stop-loss (2 x ATR) s'il est touché, sinon vente après --duree bougies ;
 - frais Binance (≈ 0,1 % par côté) et glissement de prix (≈ 0,05 % par côté) déduits ;
 - une seule position à la fois par crypto.
"""
import argparse
import time

import numpy as np
import pandas as pd

from sonar import fetch_klines, ajouter_indicateurs, VIP_WATCHLIST

# Liste FIXE (pas le top du jour) : choisir après coup les cryptos qui ont monté fausserait le test.
SYMBOLES_DEFAUT = VIP_WATCHLIST + ['BNBUSDT', 'ADAUSDT', 'DOGEUSDT', 'AVAXUSDT', 'LINKUSDT']
WARMUP = 50  # bougies ignorées au début (indicateurs pas encore stables)


def charger_historique(symbole, jours):
    fin = time.time() * 1000
    debut = fin - jours * 86400 * 1000
    morceaux = []
    while debut < fin:
        df = fetch_klines(symbole, limit=1000, start=debut)
        if df.empty:
            break
        morceaux.append(df)
        debut = df['ct'].iloc[-1] + 1
        time.sleep(0.2)
    if not morceaux:
        return pd.DataFrame()
    df = pd.concat(morceaux).drop_duplicates('time').reset_index(drop=True)
    return df[df['ct'] < fin]  # uniquement des bougies closes


def simuler(df, indices, types, frais, glissement, duree):
    """Simule un trade par signal. frais/glissement en fraction (0.001 = 0,1 %)."""
    o, h, l, c = (df[k].to_numpy() for k in ('open', 'high', 'low', 'close'))
    stops = df['stop'].to_numpy()
    n = len(df)
    trades, libre_a = [], 0
    for i, type_ in zip(indices, types):
        if i < libre_a:
            continue                          # déjà en position
        e = i + 1
        if e >= n or np.isnan(stops[i]):
            continue
        entree = o[e] * (1 + glissement)
        if stops[i] >= entree:
            continue                          # le prix a déjà ouvert sous le stop : on ne prend pas
        sortie, raison, j_sortie = None, 'temps', None
        dernier = min(e + duree, n) - 1
        for j in range(e, dernier + 1):
            if l[j] <= stops[i]:
                sortie = min(stops[i], o[j]) * (1 - glissement)   # gap vers le bas = pire prix
                raison, j_sortie = 'stop', j
                break
        if sortie is None:
            sortie, j_sortie = c[dernier] * (1 - glissement), dernier
        rendement = sortie / entree - 1 - 2 * frais
        trades.append({'date': df['time'].iloc[e], 'type': type_, 'entree': entree,
                       'sortie': sortie, 'raison': raison, 'rendement': rendement})
        libre_a = j_sortie + 1
    return trades


def signaux_et_baseline(df):
    """Indices des signaux, et indices d'entrées 'au hasard' (une bougie sur 8) pour comparer."""
    n = len(df)
    sig_v = df['sig_volume'].to_numpy()
    sig_t = df['sig_tendance'].to_numpy()
    idx = [i for i in range(WARMUP, n - 1) if sig_v[i] or sig_t[i]]
    types = ['volume' if sig_v[i] else 'tendance' for i in idx]
    base = list(range(WARMUP, n - 1, 8))
    return idx, types, base


def resume(rend):
    rend = np.array(rend, dtype=float)
    if len(rend) == 0:
        return None
    gains, pertes = rend[rend > 0].sum(), -rend[rend < 0].sum()
    cumul = np.cumsum(rend)
    drawdown = (cumul - np.maximum.accumulate(np.maximum(cumul, 0))).min()
    t = rend.mean() / (rend.std(ddof=1) / np.sqrt(len(rend))) if len(rend) > 2 and rend.std() > 0 else 0
    return {'n': len(rend), 'gagnants': (rend > 0).mean() * 100, 'moyen': rend.mean() * 100,
            'median': np.median(rend) * 100, 'total': rend.sum() * 100,
            'pf': gains / pertes if pertes > 0 else float('inf'),
            'dd': drawdown * 100, 't': t}


def afficher(titre, r):
    if r is None:
        print(f"{titre:<22} aucun trade")
        return
    print(f"{titre:<22} {r['n']:>5} trades | gagnants {r['gagnants']:>4.0f} % | "
          f"moyen {r['moyen']:>+6.2f} % | médian {r['median']:>+6.2f} % | "
          f"facteur de profit {r['pf']:>4.2f} | pire série {r['dd']:>+7.1f} % | t = {r['t']:+.1f}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--jours', type=int, default=90)
    p.add_argument('--symboles', nargs='+', default=SYMBOLES_DEFAUT)
    p.add_argument('--frais', type=float, default=0.10, help="frais par côté, en %% (défaut 0,10)")
    p.add_argument('--glissement', type=float, default=0.05, help="glissement par côté, en %% (défaut 0,05)")
    p.add_argument('--duree', type=int, default=16, help="durée max d'un trade en bougies (16 = 4 h)")
    a = p.parse_args()
    frais, glis = a.frais / 100, a.glissement / 100

    tous, base_tous = [], []
    for s in a.symboles:
        try:
            df = charger_historique(s, a.jours)
            if len(df) < 200:
                print(f"{s}: pas assez de données, ignoré")
                continue
            df = ajouter_indicateurs(df)
            idx, types, base = signaux_et_baseline(df)
            t = simuler(df, idx, types, frais, glis, a.duree)
            b = simuler(df, base, ['hasard'] * len(base), frais, glis, a.duree)
            for x in t:
                x['symbole'] = s
            tous += t
            base_tous += b
            print(f"{s:<10} {len(df)} bougies, {len(t)} trades")
        except Exception as e:
            print(f"{s}: erreur {type(e).__name__} {e}")

    if not tous:
        print("Aucun trade : rien à analyser.")
        return

    print(f"\n===== RÉSULTATS NETS ({a.jours} jours, frais {a.frais} % + glissement {a.glissement} % par côté) =====")
    afficher("Tous les signaux", resume([x['rendement'] for x in tous]))
    for type_ in ('tendance', 'volume'):
        afficher(f"  dont {type_}", resume([x['rendement'] for x in tous if x['type'] == type_]))
    afficher("Entrées au hasard", resume([x['rendement'] for x in base_tous]))

    pd.DataFrame(tous).to_csv('trades_backtest.csv', index=False)
    print("\nDétail de chaque trade : trades_backtest.csv")

    r, b = resume([x['rendement'] for x in tous]), resume([x['rendement'] for x in base_tous])
    print("\nLecture :")
    if r['n'] < 100:
        print(f" - Seulement {r['n']} trades : trop peu pour conclure. Allonge --jours ou ajoute des cryptos.")
    if r['moyen'] <= 0:
        print(" - Gain moyen négatif après frais : les signaux perdent de l'argent sur cette période.")
    elif b and r['moyen'] <= b['moyen']:
        print(" - Les signaux ne font pas mieux que des entrées au hasard : aucun avantage prouvé.")
    elif abs(r['t']) < 2:
        print(" - Résultat positif mais pas statistiquement solide (|t| < 2) : peut être de la chance.")
    else:
        print(" - Résultat positif et plutôt solide sur cette période. À re-tester sur une AUTRE période")
        print("   (ex. --jours 180 puis comparer les 90 premiers et 90 derniers jours) avant d'y croire.")
    print(" - Le marché change : un bon backtest passé ne garantit rien pour la suite.")


if __name__ == "__main__":
    main()
