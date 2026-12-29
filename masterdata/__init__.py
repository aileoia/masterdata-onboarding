"""Association master data behind a backend-agnostic, strictly typed interface.

See openspec/specs/association-master-data/spec.md. Consumers import the
records from masterdata.model and talk to a masterdata.interface.MasterData
backend: masterdata.grist for the servers, masterdata.memory for tests.
"""
