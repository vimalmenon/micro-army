"""Shared utilities for micro-army services.

Available modules:
    secret_manager — Fetch secrets from AWS Secrets Manager with caching
    log_config     — Structured JSON logging for Loki/ELK ingestion
    metrics     — Prometheus metrics middleware + /metrics endpoint
    health      — Canonical /health response contract (liveness/readiness/deps)
"""
