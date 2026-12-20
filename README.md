# GNSS RTK Positioning for Cooperative UAV Collision Warning

This study examined how often a moving GNSS receiver provided a filtered position and a valid velocity estimate at the same observation epoch. A trolley carrying a u-blox EVK-F9P traversed four routes on the Hong Kong Polytechnic University campus. [Motion Lab](Motion_Lab/README.md) recorded observations at 1 Hz.

## Dynamic positioning results

The three-dimensional root mean square (RMS) separation measures agreement between the receiver trajectory and the reference trajectory supplied by the project supervisor’s laboratory. Each value covers the full route.

| Route | Environment | Epochs | 3D RMS separation (m) | Complete states |
| --- | --- | ---: | ---: | ---: |
| [E1](Experiments/E1/) | Open walkway | 332 | 0.209 | 332 |
| [E2](Experiments/E2/) | Enclosed courtyard | 226 | 5.764 | 55 |
| [E3](Experiments/E3/) | Narrow passages and overhead structures | 293 | 24.736 | 0 |
| [E4](Experiments/E4/) | Plaza, trees and covered walkways | 405 | 7.762 | 0 |

A filtered position and a valid receiver velocity were available at 387 of 1,256 epochs (30.81%). On E3 and E4, the receiver obtained no RTK fixed solution, so the filter could not initialise. At matched epochs, filtering increased 3D RMS separation by 0.58% on E1 and reduced it by 1.75% on E2.

[Results tables](Experiments/tables/) · [Figures](Experiments/figures/) · [Interactive replay](Experiments/Replay.html)

## Analysis

The [analysis script](Experiments/compare.py) aligns reference samples with GNSS epochs, reruns the position filter and checks the results against Tables 4.1–4.5. Run the following commands from the repository root with Python 3.10 or later.

```console
python -m pip install -r Motion_Lab/requirements.txt
python -B Experiments/compare.py
```
