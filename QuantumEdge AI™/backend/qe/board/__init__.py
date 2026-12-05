"""Market board: stocks, ETFs, MCX futures, monthly index and stock options (display only).

Reads the extra segments the recorder subscribes (tools/extra_segments.py) straight
from the session folder. Isolation rule, as for the context and chart-study packages: nothing
in the decision pipeline imports this package, and these contracts are not in the
pipeline's universe (decision_use = False).
"""
