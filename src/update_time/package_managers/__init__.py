"""Drive the external package managers that update dependency manifests, one subpackage per ecosystem.

The subpackages `python`, `node`, and `maven` detect which manager governs a project, apply Update-time's
cooldown, run the manager, and report what changed. The managers work too differently to share one interface. The
modules beside the subpackages hold what they do share: the check of a manager's version, the cooldown it takes, the
settings it reads, and the log of the versions it moved.
"""
