"""Realistic simulator for tuning the detection (bench: radar/outils/banc.py).

scene.py  : what is out there, as a function of time (drone, ground, tree line, distractors) + ground truth.
radar.py  : FakePhaser / SceneSDR, the same interface as the hardware, so server.Scanner runs unchanged.
"""
