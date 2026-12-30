# SPDX-License-Identifier: Apache-2.0
"""Opt-in ExecuTorch integration and greedy comparison on single-pool traces."""

import argparse
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

import arenaplan as ap
from arenaplan.adapters import EXECUTORCH_COMMIT, executorch_algorithm


def candidate(instance: ap.Instance) -> ap.Placement:
    """Translate an interval trace into real TensorSpecs for the upstream planner."""
    import torch
    from executorch.exir.tensor import TensorSpec

    if (len(instance.pools) != 1 or instance.pools[0].reserved or instance.conflicts
            or len({b.alignment for b in instance.buffers}) != 1):
        raise ap.UnsupportedError("expected a single unreserved pool and uniform alignment")
    graph = torch.fx.Graph()
    specs = []
    for i, buffer in enumerate(instance.buffers):
        if (buffer.fixed_offset is not None or buffer.alias_of is not None or len(buffer.intervals) != 1
                or not buffer.size or buffer.size % buffer.alignment):
            raise ap.UnsupportedError("expected padded positive single-interval activations without views or pins")
        spec = TensorSpec(torch.uint8, torch.Size([buffer.size]))
        spec.realign(buffer.alignment)
        start, end = buffer.intervals[0]
        spec.lifetime = [start, end - 1]
        node = graph.placeholder(f"input_{i}")
        node.meta["spec"] = spec
        specs.append(spec)
    graph.output(None)
    module = torch.fx.GraphModule(torch.nn.Module(), graph)
    upstream = executorch_algorithm().upstream
    result = upstream.greedy(instance.buffers[0].alignment, specs, module, None)
    return [{"id": b.id, "pool": instance.pools[0].id, "offset": result.spec_dict[s].mem_offset}
            for b, s in zip(instance.buffers, specs, strict=True)]


def exercise() -> dict:
    """Export twice, load both serialized programs and compare their CPU results."""
    import torch
    from executorch.exir import ExecutorchBackendConfig, to_edge
    from executorch.exir.memory_planning import (
        MemoryPlanningAlgorithmSuite,
        get_node_tensor_specs,
    )
    from executorch.exir.passes.memory_planning_pass import MemoryPlanningPass
    from executorch.runtime import Runtime

    class Residual(torch.nn.Module):
        def forward(self, x):
            active = torch.relu(x)
            squared = active * active
            return torch.relu(squared + x)

    model = Residual().eval()
    inputs = [torch.arange(-16, 16, dtype=torch.float32).reshape(4, 8) / scale for scale in (1, 4, 16)]
    algorithm = executorch_algorithm(work_budget=1000)
    checked = {}

    def capture(alignment, specs, graph_module, graph_signature, extra_padding):
        result = algorithm(alignment, specs, graph_module, graph_signature, extra_padding)
        ordered = list(dict.fromkeys(s for n in graph_module.graph.nodes
                                     for s in get_node_tensor_specs(n) if s in specs))
        if (len(ordered) != len(specs) or extra_padding or len(result.bufsizes) != 2
                or any(s.storage_base is not None or result.spec_dict[s].mem_id != 1 for s in ordered)):
            raise ValueError("unexpected storage policy in the residual graph")
        evidence = algorithm.last_evidence
        raw = {"name": "executorch", "pools": [{"id": "1", "capacity": evidence["objective"]["pool_limits"]["1"]}],
               "buffers": [{"id": f"tensor-{i}", "allowed_pools": ["1"], "size": s.allocated_memory,
                            "alignment": alignment, "intervals": [[s.lifetime[0], s.lifetime[1] + 1]]}
                           for i, s in enumerate(ordered)],
               "assumptions": ["Caller tensor bounds and lifetimes are sound.",
                               "The suite already applied input/output policy.",
                               f"ExecuTorch interface {EXECUTORCH_COMMIT}."]}
        placements = [{"id": f"tensor-{i}", "pool": "1", "offset": result.spec_dict[s].mem_offset}
                      for i, s in enumerate(ordered)]
        instance = ap.parse_instance(raw)
        report = {"placement": placements, "evidence": evidence}
        if (ap.verify_evidence(instance, report)["status"] != "checked feasible"
                or ap.pool_heights(instance, placements)["1"] != result.bufsizes[1]):
            raise ValueError("exported offsets or arena size did not replay")
        checked.update(instance=raw, baseline=evidence["baseline_placement"], placement=placements)
        return result

    outputs = []
    for suite in (MemoryPlanningAlgorithmSuite(), MemoryPlanningAlgorithmSuite(algo_list=[capture])):
        edge = to_edge(torch.export.export(model, (inputs[0],)))
        config = ExecutorchBackendConfig(memory_planning_pass=MemoryPlanningPass(memory_planning_algo=suite))
        serialized = edge.to_executorch(config).buffer
        program = Runtime.get().load_program(serialized)
        method = program.load_method("forward")
        values = [method.execute([x])[0].clone() for x in inputs]
        if not all(torch.equal(value, model(x)) for x, value in zip(inputs, values, strict=True)):
            raise ValueError("ExecuTorch and eager execution differed")
        outputs.append(torch.stack(values).numpy().tobytes())
    if outputs[0] != outputs[1] or not checked:
        raise ValueError("no matching checked execution")
    checked["provenance"] = {"source": "benchmarks/executorch_run.py", "license": "Apache-2.0",
                             "kind": "constructed residual graph, real CPU export and execution",
                             "executorch_commit": EXECUTORCH_COMMIT, "executorch": version("executorch"),
                             "torch": version("torch"), "compared_bytes": len(outputs[0]),
                             "output_sha256": hashlib.sha256(outputs[0]).hexdigest()}
    return checked


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("residual.json"),
                        help="save the new trace here instead of replacing benchmarks/residual.json")
    parser.parse_args().output.write_text(
        json.dumps(exercise(), indent=2) + "\n", encoding="utf-8", newline="\n")
