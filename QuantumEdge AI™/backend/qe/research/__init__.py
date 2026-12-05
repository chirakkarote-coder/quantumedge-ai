"""Research Lab machinery: backtests over recorded or simulated sessions, signal
validation, mistake analytics, trade research and a strategy builder.

Research runs build their own Platform instances (paper only, live lock checked
as usual) and never touch the running session. Results are evidence for a human
review; nothing here changes configuration or feeds the running pipeline.
"""
