# Experiment Design

Design for the experiment being run alongside the base refactor of the app to
Python (the simple AI chat app). Requirements are listed below; the remaining
sections are still to be designed.

## Context

- The app is being refactored from Node/TypeScript to Python in a separate PR.
- This document captures the experiment design so it can be reviewed and
  refined independently of the refactor.

## Requirements

- Target system: five as a single-agent LLM system, written in Python.
- Architecture: API + service layers, with a separate web UI consuming the API.
- Internals: capable of concurrency and parallelism in its internal processes.
- Storage: a workspace (a dedicated filesystem directory) holds its data, either as files or within one or more SQLite databases.
- LLM calls: asynchronous by nature and queued when N max in-flight requests are already running, to keep the system responsive and leave room for concurrency, parallelism and future needs.
- Tools: supports tool calls from the model, with tools hot-addable at runtime.
- Self-modification: five can write its own tools, data, memories, knowledge, databases and processes.
  - Processes are the background work mechanism, akin to sub-agents. A process can be ephemeral, continuous, scheduled or reactive.
- Events: all events are persisted and readable by the model through tooling.
- Context: efficient and dynamically managed, so it works with both small and big models.
- Learning: self-reflects and continuously learns as it works.
  - Self model: five maintains a model of itself, kept up to date through self-reflection.
- Autonomy: moves forward on its own; no user message is required to keep it going.
- Chat: a user can also talk to five directly, as it does today.

## Goals

_TBD_

## Non-goals

_TBD_

## Hypotheses

_TBD_

## Variables

- Independent: _TBD_
- Dependent: _TBD_
- Controlled: _TBD_

## Metrics

_TBD_

## Protocol

_TBD_

## Risks and open questions

_TBD_
