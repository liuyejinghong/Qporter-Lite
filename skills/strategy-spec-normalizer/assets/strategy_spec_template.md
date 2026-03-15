# Strategy Spec: <strategy title>

## Intent

<one-paragraph summary of what the strategy tries to do>

## Market

- Exchange: Binance USD-M Futures
- Symbol: <symbol or TBD>
- Preferred execution timeframes:
  - <timeframe 1>
  - <timeframe 2>

## Entry logic

- <entry rule 1>
- <entry rule 2>

## Exit logic

- <exit rule 1>
- <exit rule 2 or TBD>

## Default parameters

- `<param_1>`: <value>
- `<param_2>`: <value>

## Constraints

- <constraint 1>
- <constraint 2>

## Assumptions

- <assumption 1>
- <assumption 2>

## Clarification Notes

- <what the user confirmed explicitly>
- <which defaults were suggested and accepted>

## Validation workflow

1. Generate `config/strategies/<strategy_id>.yaml`
2. Generate `src/qporter_lite/strategy/<strategy_id>.py`
3. Sync local Binance USD-M data
4. Run backtests on preferred timeframes
5. If weak, optimize across timeframe and parameters
