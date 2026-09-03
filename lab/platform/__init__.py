"""Infrastructure seams: cache, revocation, object storage, queue.

Every module here has the same shape and it is deliberate — an interface, a real
implementation, and a local one that needs nothing installed. Forge API has to
keep running with none of this configured, exactly as it keeps running with no
database: the instrument works, and what changes is what the platform can do
around it.
"""
