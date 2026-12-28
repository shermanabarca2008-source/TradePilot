"""Convierte la respuesta JSON de /backtest/run en una tabla de terminal."""
import json
import sys

NAMES = {'adaptive':'Adaptativa','trend_following':'Tendencia','mean_reversion':'Reversion',
         'buy_hold_20pct':'Mantener 20%','cash':'Efectivo'}


def render(data):
    if not isinstance(data,dict) or 'windows' not in data:
        detail = data.get('detail','Formato inesperado') if isinstance(data,dict) else 'Formato inesperado'
        raise ValueError(str(detail))
    costs = data['costs_per_side']
    lines = [f"Backtesting tecnico: {data['symbol']} | {data['closed_bars_available']} velas cerradas",
             f"Costos hipoteticos por lado: comision {costs['fee_bps']} pb, deslizamiento {costs['slippage_bps']} pb",
             'Sin noticias historicas ni ordenes; cada tramo empieza con $300.']
    for window in data['windows']:
        lines.extend(['', f"{window['name']}: {window['first_session']} a {window['last_session']} ({window['sessions']} sesiones)",
                      f"{'Metodo':<15} {'Equity neto':>12} {'Retorno %':>11} {'DD max %':>10} {'Cerradas':>9} {'Stops':>6}"])
        for r in window['results']:
            lines.append(f"{NAMES.get(r['strategy'],r['strategy']):<15} {r['end_equity_net_usd']:>12} "
                         f"{r['return_pct']:>11} {r['max_drawdown_pct']:>10} {r['closed_trades']:>9} {r['stop_exits']:>6}")
    lines.extend(['','DD max: caida maxima del equity neto a cierre, en porcentaje positivo.',
                  'Resultados experimentales. No validan operaciones futuras.'])
    return '\n'.join(lines)


def main():
    try:
        print(render(json.load(sys.stdin)))
        return 0
    except (ValueError,KeyError,TypeError,AttributeError) as exc:
        print(f'No se pudo presentar el backtest: {exc}',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
