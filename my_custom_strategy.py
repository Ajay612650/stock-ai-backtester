import backtrader as bt

class BollingerBreakout(bt.Strategy):
    params = (('period', 20), ('devfactor', 2.0),)

    def __init__(self):
        self.boll = bt.indicators.BollingerBands(
            period=self.params.period,
            devfactor=self.params.devfactor
        )

    def next(self):
        if not self.position:
            if self.data.close[0] > self.boll.lines.top[0]:
                self.buy()
        else:
            if self.data.close[0] < self.boll.lines.mid[0]:
                self.sell()
