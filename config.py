from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATABASE_PATH = ROOT / "data" / "orderbook.db"
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)

# Binance USDⓈ-M Futures: WebSocket market data only. No REST and no API keys.
WS_PUBLIC_BASE = "wss://fstream.binance.com/public/stream"
WS_MARKET_BASE = "wss://fstream.binance.com/market/stream"
SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'BCHUSDT', 'XRPUSDT', 'DOGEUSDT', 'BNBUSDT', 'FXSUSDT', 'BLESSUSDT', 'LISTAUSDT', 'BULLAUSDT', 'ARIAUSDT', 'RDNTUSDT', 'AIOTUSDT', 'PTBUSDT', 'ONUSDT', 'INXUSDT', 'AKEUSDT', 'CYSUSDT', 'SAHARAUSDT', 'MONUSDT', 'IDOLUSDT', 'AVAAIUSDT', 'RPLUSDT', 'BABYUSDT', 'GUAUSDT', 'MUBARAKUSDT', 'ICNTUSDT', '1000PEPEUSDT', 'SLERFUSDT', 'APRUSDT', 'KAVAUSDT', 'REZUSDT', 'SQDUSDT', 'TACUSDT', 'LUNA2USDT', 'INITUSDT', 'TURBOUSDT', 'HUSDT', 'TAUSDT', 'LDOUSDT', 'CROSSUSDT', 'PROMUSDT', 'BEAMXUSDT', 'KASUSDT', 'PIPPINUSDT', 'USELESSUSDT', 'SHELLUSDT', 'DOODUSDT', 'GUSDT', '1000BONKUSDT', 'JASMYUSDT', 'SKLUSDT', 'ASRUSDT', 'SENTUSDT', 'IOTAUSDT', 'ATUSDT', 'TRUMPUSDT', 'ZECUSDT', 'BIOUSDT', 'SPKUSDT', 'ONTUSDT', 'ZEREBROUSDT', '1000LUNCUSDT', 'HOMEUSDT']
ORDERBOOK_DEPTH = 20
WS_UPDATE_SPEED = "100ms"

# Order-book wall detection
SEARCH_DISTANCE_PCT = 3.0
WALL_MIN_NOTIONAL_USDT = 3_000.0      # было 100_000: у мелких монет таких стен просто нет (главная причина «только XRP»)
WALL_RELATIVE_MULTIPLIER = 5.0
WALL_CLUSTER_GAP_TICKS = 2          # считается от реального шага цены в стакане, а не от угаданного tick_size
WALL_MATCH_TICKS = 3
WALL_MATCH_PCT = 0.03            # допуск сопоставления стены между обновлениями, % от цены (чтобы стены BTC/ETH не «мигали»)
MIN_WALL_LIFETIME_SECONDS = 10.0
# Wall must retain at least this fraction of its peak notional while tracked.
MIN_WALL_STABILITY_RATIO = 0.50
MAX_WALL_SINGLE_UPDATE_DROP = 0.35
WALL_NEAR_DISTANCE_PCT = 0.30
MIN_ABSORPTION_RATIO = 0.03
MIN_ABSORPTION_TRADES = 3

# Wall must receive new displayed liquidity during its lifetime.
MIN_WALL_REPLENISH_RATIO = 0.03

# Cancel immediately when displayed wall liquidity falls too quickly.
MAX_WALL_RAPID_DROP = 0.35

# Do not enter when execution spread is too wide.
MAX_ENTRY_SPREAD_PCT = 0.08
REACTION_LOOKBACK_SECONDS = 5.0
REACTION_TICKS = 2
REACTION_PCT = 0.01             # минимальный отскок цены, % (минимум 1 тик); раньше было 2 тика — для BTC это шум

# DEMO trading only. No private API / order endpoint exists in this project.
DEMO_START_BALANCE_USDT = 100.0
DEMO_LEVERAGE = 1
DEMO_MARGIN_USDT = 25.0
TAKER_FEE_RATE = 0.0005
SLIPPAGE_TICKS_PER_SIDE = 1
STOP_BUFFER_TICKS = 2


# TP / SL в ПРОЦЕНТАХ от цены входа: одинаково работает для BTC и для мелких монет.
# Комиссии за круг ~0.1% (2 x TAKER_FEE_RATE), поэтому TP должен быть заметно больше.
DEMO_TP_PCT = 0.12765957
DEMO_SL_PCT = 0.21276596
DEMO_MIN_TP_TICKS = 4    # TP/SL не ближе этого числа тиков (защита от слишком крупного тика)
# Старые значения в тиках: используются только analytics/backtester.py
DEMO_TP_TICKS = 12
DEMO_SL_TICKS = 20
# Grid evaluated by: python -m analytics.backtester
BACKTEST_TP_TICKS = (12, 16, 20)
BACKTEST_SL_TICKS = (8, 12, 16, 20)

RECONNECT_DELAY_SECONDS = 5
STALE_BOOK_SECONDS = 10
DASHBOARD_REFRESH_SECONDS = 1.0
LOG_PATH = LOG_DIR / "masb_orderbook_demo.log"
STATE_PATH = ROOT / "data" / "demo_state.json"   # main.py пишет, positions.py читает
TRADES_HISTORY_PATH = ROOT / "data" / "trades_history.json"  # полная история закрытых DEMO-сделок
STATE_PATH.parent.mkdir(exist_ok=True)
STATE_WRITE_SECONDS = 0.5

# Independent time-exit strategy storage (same market feed, separate positions/history).
TIME_STATE_PATH = ROOT / "data" / "demo_state_time.json"
TIME_TRADES_HISTORY_PATH = ROOT / "data" / "trades_history_time.json"
TIME_CHECK_INTERVAL_SEC = 1.0  # контрольная проверка: чистый PnL + стенка + реакция цены
TIME_MAX_HOLD_SEC = 60.0        # принудительное закрытие убыточной позиции (подбирается тестами)
TIME_MIN_NET_USDT = 0.0
# Выход по состоянию стенки (time-стратегия). Лимит убытка = stop_loss сигнала (DEMO_SL_PCT).
TIME_WALL_MIN_KEEP_RATIO = 0.50  # стенка < 50% от своего пика -> WALL_WEAK (резкое падение: MAX_WALL_RAPID_DROP)
TIME_WALL_BREAK_TICKS = 1        # цена за краем стенки на столько тиков -> WALL_BREAK

# Momentum Breakout (independent paper strategy; uses existing aggTrade + depth feeds).
MOMENTUM_ENABLED = True
MOMENTUM_LEVEL_LOOKBACK_M5 = 20
MOMENTUM_MIN_TOUCHES = 2
MOMENTUM_LEVEL_TOLERANCE_PCT = 0.05
MOMENTUM_BREAKOUT_BUFFER_PCT = 0.015
MOMENTUM_VOLUME_MULTIPLIER = 2.0
MOMENTUM_AGGRESSOR_RATIO = 0.65
MOMENTUM_MAX_SPREAD_PCT = 0.08
MOMENTUM_BOOK_IMBALANCE_MIN = 0.05
MOMENTUM_TP_PCT = 0.18
MOMENTUM_SL_PCT = 0.12
MOMENTUM_MAX_HOLD_SEC = 60.0
MOMENTUM_FADE_WINDOW_SEC = 10.0
MOMENTUM_STATE_PATH = ROOT / "data" / "momentum_state.json"
MOMENTUM_HISTORY_PATH = ROOT / "data" / "momentum_trades.json"
