"""Design plug-ins. Each module exposes ``assign`` and ``estimate``."""

from experiment_flight_sim.designs import cuped, geo, switchback, user_level

__all__ = ["cuped", "geo", "switchback", "user_level"]
