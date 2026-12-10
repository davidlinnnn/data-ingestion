"""Admission's side of the start contract with the workers (#207); the start itself is checked on
Temporal in test_dispatcher.py."""

import hashlib
import json
from importlib.resources import files

from kp_admission.dispatcher import QUEUES, deployment_name, priority, task_queue, workflow_type

# The copies each release unit keeps (#208 item 4); tests/test_boundary.py checks they agree.
WORKFLOW_START_SHA256 = "4841a598941ecdda04a4fb9e1a2b249f1ac74a14488a109ba5fc54e54e457f65"
CHECK_PDF_SHA256 = "116c1dba238065b19e0d2c839765cbce8eae4f4ef710e8545ecd104934a16c60"
EXAMPLE = json.loads((files("kp_admission") / "workflow_start.json").read_text())


def test_the_constants_match_the_contract_example():
    version = EXAMPLE["input"]["adopted_version"]
    assert workflow_type(version) == EXAMPLE["workflow"]
    assert deployment_name(version) == EXAMPLE["deployment"]
    assert task_queue(version) == EXAMPLE["task_queue"]
    assert list(QUEUES) == EXAMPLE["queues"]
    assert {p: priority(p).priority_key for p in EXAMPLE["priority_keys"]} == EXAMPLE[
        "priority_keys"
    ]


def test_the_workflow_type_is_the_family_of_the_version():
    assert workflow_type("markdown@1") == "markdown"
    assert workflow_type("paper-pdf@12") == "paper-pdf"


def test_the_shared_files_are_the_pinned_ones():
    """The start example and the adoption gate's check.pdf have a copy in each release unit
    (#208 item 4): a change to either is made in both, and moves both pins."""
    package = files("kp_admission")
    pinned = {"workflow_start.json": WORKFLOW_START_SHA256, "check.pdf": CHECK_PDF_SHA256}
    assert {
        name: hashlib.sha256((package / name).read_bytes()).hexdigest() for name in pinned
    } == pinned
