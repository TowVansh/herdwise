"""Runs the Streamlit app headless once and fails on any exception. Usage: py smoke_test.py"""
import os

from streamlit.testing.v1 import AppTest

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
at = AppTest.from_file("app.py", default_timeout=120).run()
assert not at.exception, at.exception
for name, sl in (("Subscribers", 1000), ("Contracts per subscriber, per leg", 100)):
    next(s for s in at.slider if s.label == name).set_value(sl)
at.run()
assert not at.exception, at.exception
print("ok:", [m.label + " = " + m.value for m in at.metric][:6])
