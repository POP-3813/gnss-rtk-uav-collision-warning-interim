# Motion Lab

Motion Lab processes GNSS navigation data on a ground computer. The receiver computes the real-time kinematic (RTK) position and reports three velocity components. Motion Lab filters the position and retains the receiver’s velocity estimates.

## State estimation and synchronisation

Motion Lab groups four [UBX messages](app/ubx.py) by observation epoch to obtain position, velocity, solution quality and GPS time. In Dynamic mode, the [Kalman filter](app/position.py) uses a constant-velocity model in a local east, north and up (ENU) frame. The first valid RTK fixed solution initialises the filter. Subsequent fixed and float positions are eligible for updates.

Motion Lab outputs the filtered position and receiver velocity in Earth-centred, Earth-fixed (ECEF) coordinates. In Dual mode, the [pairing routine](app/record.py) matches observations with identical GPS week numbers and integer times of week in milliseconds.

## Experimental configuration

The [E1–E4 trials](../Experiments/) used a single receiver in Dynamic mode at 1 Hz. u-center forwarded SatRef corrections over UART1. Motion Lab read UBX-NAV-PVT, UBX-NAV-HPPOSECEF, UBX-NAV-VELECEF and UBX-NAV-TIMEGPS through a separate USB interface.

For live acquisition on Windows, install the [Python dependency](requirements.txt), launch [Start_Single.cmd](Start_Single.cmd) or [Start_Dual.cmd](Start_Dual.cmd), select the motion profile and confirm the data ports. The dashboard displays the trajectory, velocity and solution status. Selecting **Stop recording** closes the session and initiates the UBX and CSV timestamp check.

[Study overview](../README.md) · [Source code](app/) · [Software tests](tests/)
