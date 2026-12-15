# Usage demo

`usage-demo.mp4` (also `usage-demo.gif`) shows the service in use: write protection, registering a component, publishing an immutable version (idempotent republish, 409 on changed content), reading a frozen version, and restoring published versions with `python -m app.ops.restore` (dry run, restore, repeat, refused tampered backup).

It is not a live screen capture. It was generated from one real session: the commands were executed against a throwaway service and data directory, and their real output (trimmed to the relevant fields, temporary paths removed) was rendered as terminal frames. The restore part used a copy of the real ARKA version store. The API key shown is a throwaway demo value.
