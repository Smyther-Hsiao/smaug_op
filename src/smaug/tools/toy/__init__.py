"""Toy simulation tools for SMAUG examples and tests.

The ``branin`` module wraps the analytic Branin function as a "simulation" that
runs locally in a background process, so the full SMAUG tool interface (setup,
submit, job status, postprocess, cancel) can be exercised without a scheduler.
"""
