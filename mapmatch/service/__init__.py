"""HTTP front end for the map-matching engine.

`contract` holds the Atlas wire format, `adapter` turns one request into a
matched line, `health` answers liveness, and `app` is the server. The engine
itself (`mapmatch.engine`) is used as a library and is not modified.
"""
