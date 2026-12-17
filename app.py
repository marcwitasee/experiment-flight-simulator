"""Streamlit entry point for the Experiment Flight Simulator.

The UI lives in ``experiment_flight_sim.app_ui`` and is imported only when
Streamlit runs this script (``__name__ == "__main__"``). Spawned simulation
workers re-import this file as ``__mp_main__``; keeping it thin means they do
not import Streamlit, which keeps each worker small inside the ~1 GB memory
budget of Streamlit Community Cloud.
"""

if __name__ == "__main__":
    from experiment_flight_sim.app_ui import main

    main()
