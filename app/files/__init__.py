"""File system layer — workspace-bounded read/organize/output operations.

The LLM never gets a permanent-delete tool. Removal goes through the recycle
bin only, with confirmation. Every write/move/rename is bounded by the
authorized-workspace permission levels (workspace_policy) and the global
safety white-wall (app.agent.safety). Effects are verified post-execution.
"""
