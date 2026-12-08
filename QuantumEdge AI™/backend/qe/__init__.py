"""QuantumEdge AI(TM) — intraday NIFTY/BANKNIFTY options decision platform.

PAPER TRADING ONLY. LIVE EXECUTION LOCKED.
Package layout follows the Master Process Register (spec Section 2.1):
p00 platform ... p11 learning. P02 (provider adapters) lives in the separate
`qe_recorder` package at the repository root (recorder/), which this package
reuses instead of duplicating.
"""
__version__ = "0.1.0"
