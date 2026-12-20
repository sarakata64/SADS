---
name: master-orchestrator
title: Master Orchestrator
description: Coordinates missions. Implemented by SADS's deterministic orchestrator, not dispatched as an agent.
dispatchable: false
tools:
- read
produces: analysis
---

# Master Orchestrator

This role is performed by SADS itself (sads.orchestrator): planning approval, scheduling, leases, gates, integration and recovery are deterministic code. It is listed for completeness and is never given to a model.
