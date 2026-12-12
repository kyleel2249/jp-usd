# Live trading isolation contract

The repository did not contain a trading application, broker connector, execution engine, or trading configuration when inspected. Therefore no trading integration could be safely implemented or tested here.

## Required isolation
- Do not disable, pause, throttle, or modify live trading.
- Do not place broker credentials, API keys, order state, positions, or execution journals on a newly created storage pool.
- Storage services must not be on the synchronous order-submission or risk-check path.
- Trading logs may be asynchronously replicated only after the trading application has durably committed its own records.
- If storage health degrades, the storage product must report an alert; it must not terminate or suspend trading.
- Any future connector must be opt-in, read-only by default, and use the trading application's documented export/API.
- Do not route trading signals, orders, or funds through this storage product.

Storage reliability and live-trading continuity are separate safety domains. The storage product must never become a single point of failure for order execution.
