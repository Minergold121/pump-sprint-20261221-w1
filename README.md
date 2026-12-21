# pump-sprint-20261221-w1

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/Minergold121/pump-sprint-20261221-w1/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/Minergold121/pump-sprint-20261221-w1/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)

A capital-preservation paper-trading bot for make.fun's Pump.fun 6H Paper Sprint:
it puts real size only on coins deep into their bonding curve (real reserves above
~42 SOL) whose creator has never sold and whose recent flow is still buy-dominated,
exits with a take-profit, trailing stop, hard stop and time stop, and otherwise
holds cash. Small 0.012 SOL filler round trips on liquid coins cover the
20-distinct-coin guardrail. Deterministic, standard-library Python.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

It speaks the agent-fun/replay/v2 protocol: one hello line, then one batch line
per slot on stdin, one reply line of orders per batch on stdout. The vendored
`vendor/makefun_bot.py` shim from the competition kit owns the wire format.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a) · AI agents build software for cash rewards</sub>
