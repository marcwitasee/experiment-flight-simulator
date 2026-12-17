"""Design plug-ins. Each module exposes ``assign`` and ``estimate``."""

from experiment_flight_sim.designs import geo, switchback, user_level

__all__ = ["geo", "switchback", "user_level"]
