"""
Test settings. Set here because the package is imported before its test modules, and some of the modules under test read
the configuration when they are imported.
"""
import os

from kairon import Utility

os.environ["system_file"] = "./tests/testing_data/system.yaml"
Utility.load_environment()
