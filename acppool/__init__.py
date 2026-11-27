"""A pool of ACP agents run for an app: a supervisor that owns their adapter processes, so a turn outlives the app's
restart, and the client the app commands it with. Standard library only; it imports nothing of the app's."""
