"""Reading the client's warehouse from the user's own computer (BB-1804).

The Snowflake login stays in this computer's credential store, every statement passes
backbone-runner's read-only guard, and nothing read here is sent to Backbone.
"""
