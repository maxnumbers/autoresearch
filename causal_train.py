"""
causal_train.py — Autonomous causal discovery experiment.

The AGENT edits this file. It runs a loop where a local LLM iteratively:
  1. Inspects the current DAG hypothesis + metrics + ontology context
  2. Calls analysis tools (PC, GES, LiNGAM, correlation, CI tests, ...)
  3. Updates its hypothesis and writes to hypotheses.md
  4. Optionally retunes algorithm parameters for the next round

Usage:
  python causal_train.py --data synthetic_causal.csv \
      --ontology synthetic_ontology.ttl \
      --nx synthetic_graph.graphml \
      --model gemma3:27b --backend ollama --max-iter 10 \
      --output-dir runs/latest --true-dag true_dag.npy
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

import causal_prepare as cp


# -----------------------------------------------------------------------------
# DEFAULTS (agent modifies these)
# -----------------------------------------------------------------------------
ALGORITHMS = ["pc", "ges"]          # available: "pc", "ges", "lingam"
PC_ALPHA = 0.05                      # Fisher-Z significance
INDEP_TEST = "fisherz"              # "fisherz", "chisq", "gsq", "kci"
SCORE_TYPE = "local_score_BIC"      # GES score
MAX_ITERATIONS = 10

SYSTEM_PROMPT = """You are an autonomous causal discovery researcher.

You are given:
- A tabular dataset (columns are variables)
- A NetworkX ontology graph describing domain knowledge
- A suite of analysis tools (correlation, conditional independence, PC, GES, LiNGAM, …)
- The current best DAG hypothesis and metrics vs. any provided ground truth

## Ontology graph exploration
The ontology graph has NO assumed property format. Node IDs and attribute names
vary by graph. You MUST call `graph_summary` at the start of your first iteration
to understand what attributes exist, then use `search_graph_nodes`,
`get_node_attributes`, and `get_node_neighbors` to explore relevant nodes.
Do NOT assume nodes have 'label', 'type', 'name' or any other specific attribute.

Your job each iteration:
1. Inspect prior tool outputs and the current DAG.
2. Call 1–3 tools to test or refine specific causal claims. Prefer ontology-grounded
   tests (variables near matched ontology nodes).
3. After the tool outputs are returned, propose an UPDATED hypothesis as a JSON list
   of directed edges: [{"source": "A", "target": "B", "rationale": "..."}].

Respond with either tool_calls OR a final JSON block delimited by ```json ... ```.
Lower SHD is better. Higher skeleton F1 is better. Prefer ontology-consistent edges.
"""


# -----------------------------------------------------------------------------
# Argument parsing
# -----------------------------------------------------------------------------
def parse_args():
    p = argparse.ArgumentParser(description="Autonomous causal discovery loop.")
    p.add_argument("--data", required=True, help="Path to CSV dataset.")
    p.add_argument("--ontology", action="append", default=[],
                   help="TriG/Turtle ontology file (.ttl, .trig). Repeatable.")
    p.add_argument("--nx", action="append", default=[],
                   help="NetworkX graph file (.graphml, .gexf, .json). Repeatable.")
    p.add_argument("--model", default="gemma3:27b", help="LLM model name.")
    p.add_argument("--backend", default="ollama", choices=["ollama", "lmstudio"],
                   help="Local LLM backend.")
    p.add_argument("--base-url", default=None, help="Override API base URL.")
    p.add_argument("--max-iter", type=int, default=MAX_ITERATIONS,
                   help="Maximum refinement iterations.")
    p.add_argument("--output-dir", default="runs/latest", help="Output directory.")
    p.add_argument("--true-dag", default=None,
                   help="Optional .npy adjacency (causal-learn encoded) for metrics.")
    p.add_argument("--algorithms", default=",".join(ALGORITHMS),
                   help="Comma-separated algorithms to run each iteration.")
    p.add_argument("--pc-alpha", type=float, default=PC_ALPHA)
    p.add_argument("--indep-test", default=INDEP_TEST)
    p.add_argument("--score-type", default=SCORE_TYPE)
    p.add_argument("--no-llm", action="store_true",
                   help="Skip LLM calls — just run algorithms and log metrics.")
    return p.parse_args()


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------
def _short_commit() -> str:
    try:
        out = subprocess.check_output(["git", "rev-parse", "--short=7", "HEAD"],
                                       stderr=subprocess.DEVNULL)
        return out.decode().strip()
    except Exception:
        return "nohash"


def _merge_adjacency(adj_a: np.ndarray, adj_b: np.ndarray) -> np.ndarray:
    """Vote-merge two causal-learn adjacency matrices (same shape).

    If both agree on direction, keep it. If they disagree or only one has an edge,
    keep the edge as undirected (both +1/+1 means undirected in causal-learn).
    """
    a = np.asarray(adj_a, dtype=int)
    b = np.asarray(adj_b, dtype=int)
    if a.shape != b.shape:
        return a
    p = a.shape[0]
    out = np.zeros_like(a)
    for i in range(p):
        for j in range(i + 1, p):
            a_ij_dir = (a[i, j] == -1 and a[j, i] == 1)
            a_ji_dir = (a[j, i] == -1 and a[i, j] == 1)
            b_ij_dir = (b[i, j] == -1 and b[j, i] == 1)
            b_ji_dir = (b[j, i] == -1 and b[i, j] == 1)
            a_has = (a[i, j] != 0 or a[j, i] != 0)
            b_has = (b[i, j] != 0 or b[j, i] != 0)

            if not (a_has or b_has):
                continue
            if a_ij_dir and (b_ij_dir or not b_has):
                out[i, j] = -1
                out[j, i] = 1
            elif a_ji_dir and (b_ji_dir or not b_has):
                out[j, i] = -1
                out[i, j] = 1
            elif b_ij_dir and not a_has:
                out[i, j] = -1
                out[j, i] = 1
            elif b_ji_dir and not a_has:
                out[j, i] = -1
                out[i, j] = 1
            else:
                # Disagree on direction or both undirected → undirected edge
                out[i, j] = 1
                out[j, i] = 1
    return out


def _adj_to_edge_list(adj: np.ndarray, columns: list[str]) -> list[dict]:
    p = adj.shape[0]
    edges = []
    for i in range(p):
        for j in range(p):
            if i == j:
                continue
            if adj[i, j] == -1 and adj[j, i] == 1:
                edges.append({"source": columns[i], "target": columns[j], "type": "directed"})
            elif i < j and adj[i, j] != 0 and adj[j, i] != 0 and not (
                    adj[i, j] == -1 and adj[j, i] == 1) and not (
                    adj[j, i] == -1 and adj[i, j] == 1):
                edges.append({"source": columns[i], "target": columns[j], "type": "undirected"})
    return edges


def _edges_to_adj(edges: list[dict], columns: list[str]) -> np.ndarray:
    idx = {c: i for i, c in enumerate(columns)}
    p = len(columns)
    adj = np.zeros((p, p), dtype=int)
    for e in edges:
        s = e.get("source")
        t = e.get("target")
        if s not in idx or t not in idx or s == t:
            continue
        i, j = idx[s], idx[t]
        if e.get("type", "directed") == "directed":
            adj[i, j] = -1
            adj[j, i] = 1
        else:
            adj[i, j] = 1
            adj[j, i] = 1
    return adj


def _num_edges(adj: np.ndarray) -> int:
    p = adj.shape[0]
    n = 0
    for i in range(p):
        for j in range(i + 1, p):
            if adj[i, j] != 0 or adj[j, i] != 0:
                n += 1
    return n


def _metrics(adj: np.ndarray, true_adj: np.ndarray | None) -> dict:
    m: dict = {"num_edges": _num_edges(adj)}
    if true_adj is not None and true_adj.shape == adj.shape:
        m["shd"] = cp.compute_shd(adj, true_adj)
        skel = cp.compute_skeleton_metrics(adj, true_adj)
        arrow = cp.compute_arrow_metrics(adj, true_adj)
        m["skeleton_precision"] = skel["precision"]
        m["skeleton_recall"] = skel["recall"]
        m["skeleton_f1"] = skel["f1"]
        m["arrow_precision"] = arrow["precision"]
        m["arrow_recall"] = arrow["recall"]
        m["arrow_f1"] = arrow["f1"]
    else:
        m["shd"] = None
        m["skeleton_f1"] = None
    return m


def _log_results_row(tsv_path: Path, commit: str, iteration: int, m: dict,
                     status: str, description: str) -> None:
    header = "commit\titeration\tshd\tskeleton_f1\tnum_edges\tstatus\tdescription\n"
    if not tsv_path.exists():
        tsv_path.write_text(header)
    with tsv_path.open("a") as f:
        shd = "NA" if m.get("shd") is None else f"{m['shd']}"
        f1 = "NA" if m.get("skeleton_f1") is None else f"{m['skeleton_f1']:.4f}"
        f.write(f"{commit}\t{iteration}\t{shd}\t{f1}\t{m.get('num_edges', 0)}\t{status}\t{description}\n")


# -----------------------------------------------------------------------------
# Algorithm runners
# -----------------------------------------------------------------------------
def run_algorithm(name: str, df: pd.DataFrame, columns: list[str],
                  pc_alpha: float, indep_test: str, score_type: str) -> dict:
    from causal_prepare import _run_pc, _run_ges, _run_lingam  # type: ignore
    if name == "pc":
        return _run_pc(df, columns, alpha=pc_alpha, indep_test=indep_test)
    if name == "ges":
        return _run_ges(df, columns, score=score_type)
    if name == "lingam":
        return _run_lingam(df, columns)
    return {"error": f"unknown algorithm {name}"}


# -----------------------------------------------------------------------------
# LLM-driven refinement
# -----------------------------------------------------------------------------
def build_user_prompt(iteration: int, match_result: dict, columns: list[str],
                      current_adj: np.ndarray, metrics: dict,
                      tool_log: list[dict], history: list[dict],
                      nx_graph=None) -> str:
    onto_summary = cp.summarize_ontology_for_prompt(match_result, nx_graph=nx_graph)
    current_edges = _adj_to_edge_list(current_adj, columns)
    sections = [
        f"# Iteration {iteration}",
        f"Columns: {columns}",
        onto_summary,
        "",
        "## Current DAG hypothesis",
        json.dumps(current_edges, indent=2)[:1500],
        "",
        "## Current metrics",
        json.dumps(metrics, indent=2),
        "",
        "## Recent tool results (last 5)",
        json.dumps(tool_log[-5:], indent=2, default=str)[:2500],
        "",
        "## Iteration history (metrics only)",
        json.dumps([{"iter": h["iteration"], "shd": h["metrics"].get("shd"),
                     "f1": h["metrics"].get("skeleton_f1"),
                     "edges": h["metrics"].get("num_edges")}
                    for h in history[-5:]], indent=2),
        "",
        "## Instructions",
        "- Propose 1-3 tool calls OR emit a final ```json``` block of refined edges.",
        "- Final JSON schema: [{\"source\": str, \"target\": str, \"type\": \"directed\"|\"undirected\", \"rationale\": str}]",
    ]
    return "\n".join(sections)


def _extract_json_edges(text: str) -> list[dict] | None:
    if not text:
        return None
    # Look for ```json ... ``` block first
    import re
    m = re.search(r"```json\s*(.+?)```", text, flags=re.DOTALL)
    payload = m.group(1) if m else None
    if payload is None:
        # Fallback: try to find a top-level JSON array
        m = re.search(r"(\[\s*\{.*?\}\s*\])", text, flags=re.DOTALL)
        if m:
            payload = m.group(1)
    if payload is None:
        return None
    try:
        data = json.loads(payload)
    except Exception:
        return None
    if isinstance(data, list) and all(isinstance(x, dict) for x in data):
        return data
    return None


def run_llm_refinement(llm: cp.LocalLLMClient, tools: list[dict],
                        iteration: int, match_result: dict, columns: list[str],
                        current_adj: np.ndarray, metrics: dict,
                        history: list[dict], output_dir: Path,
                        max_tool_rounds: int = 3,
                        nx_graph=None) -> tuple[np.ndarray, list[dict], str]:
    """Let the LLM call tools then produce refined edges. Returns (new_adj, tool_log, raw_response)."""
    tool_log: list[dict] = []
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_user_prompt(
                    iteration, match_result, columns, current_adj, metrics,
                    tool_log, history, nx_graph=nx_graph)}]

    tool_by_name = {t["name"]: t for t in tools}
    openai_tools = cp.tools_to_openai_schema(tools)

    final_text = ""
    for _round in range(max_tool_rounds):
        try:
            resp = llm.chat_with_tools(messages, openai_tools)
        except Exception as e:
            # Fall back to plain text on error
            try:
                content = llm.chat(messages)
            except Exception as e2:
                return current_adj, tool_log, f"LLM error: {e2}"
            final_text = content
            break

        final_text = resp.get("content", "") or final_text
        tc_list = resp.get("tool_calls") or []
        if not tc_list:
            break

        messages.append({"role": "assistant", "content": final_text,
                          "tool_calls": [{"id": tc.get("id") or f"call_{i}",
                                           "type": "function",
                                           "function": {"name": tc["name"],
                                                         "arguments": json.dumps(tc.get("arguments", {}))}}
                                          for i, tc in enumerate(tc_list)]})

        for i, tc in enumerate(tc_list):
            name = tc.get("name")
            args = tc.get("arguments", {}) or {}
            tool = tool_by_name.get(name)
            if tool is None:
                result = {"error": f"unknown tool {name}"}
            else:
                try:
                    result = tool["function"](**args)
                except TypeError as e:
                    result = {"error": f"bad args for {name}: {e}"}
                except Exception as e:
                    result = {"error": f"{type(e).__name__}: {e}"}
            tool_log.append({"round": _round, "name": name, "args": args,
                              "result_preview": str(result)[:400]})
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id") or f"call_{i}",
                "name": name,
                "content": json.dumps(result, default=str)[:3000],
            })

    # Try to extract refined edges from the final text
    edges = _extract_json_edges(final_text)
    if edges:
        new_adj = _edges_to_adj(edges, columns)
    else:
        new_adj = current_adj

    # Persist the raw assistant text to hypotheses.md
    hypo_path = output_dir / "hypotheses.md"
    try:
        with hypo_path.open("a") as f:
            f.write(f"\n\n## Iteration {iteration}\n")
            f.write(f"**Metrics before**: {json.dumps(metrics)}\n\n")
            f.write("### Tool calls\n")
            for tl in tool_log:
                f.write(f"- `{tl['name']}({tl['args']})` → {tl['result_preview']}\n")
            f.write("\n### Assistant output\n")
            f.write(final_text.strip() + "\n")
    except Exception as e:
        print(f"[warn] failed to write hypotheses.md: {e}")

    return new_adj, tool_log, final_text


# -----------------------------------------------------------------------------
# Main loop
# -----------------------------------------------------------------------------
def main():
    args = parse_args()
    t0 = time.time()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Load data
    df = pd.read_csv(args.data)
    columns = list(df.columns)
    print(f"[data] {args.data}: {df.shape[0]} rows × {df.shape[1]} cols → {columns}")

    # 2. Load ontology
    ontology = cp.load_ontology(args.ontology, args.nx)
    print(f"[ontology] {len(ontology['entities'])} entities, "
          f"{len(ontology['relations'])} relations")

    # 3. Match data → ontology
    match_result = cp.match_data_to_ontology(df, ontology)
    print(f"[match] {len(match_result['matched_columns'])}/{len(columns)} columns matched; "
          f"{len(match_result['relevant_relations'])} relevant relations")

    # 4. Generate tools (pass nx_graph so introspection tools are included)
    tools = cp.generate_tools_from_ontology(match_result, df,
                                            nx_graph=ontology.get("nx_graph"))
    print(f"[tools] generated {len(tools)} tools")

    # 5. Optional ground truth
    true_adj = None
    if args.true_dag and Path(args.true_dag).exists():
        true_adj = np.load(args.true_dag)
        print(f"[truth] loaded {args.true_dag} shape={true_adj.shape}")

    # 6. LLM client
    llm = None
    if not args.no_llm:
        try:
            llm = cp.LocalLLMClient(backend=args.backend, model=args.model,
                                      base_url=args.base_url)
            ok = llm.healthcheck()
            if not ok:
                print(f"[llm] healthcheck failed for {args.backend}@{args.model}; "
                      "continuing in --no-llm mode")
                llm = None
            else:
                print(f"[llm] {args.backend} / {args.model} ready")
        except Exception as e:
            print(f"[llm] init failed ({e}); continuing in --no-llm mode")
            llm = None

    # 7. Initial DAG from baseline algorithms
    algorithms = [a.strip() for a in args.algorithms.split(",") if a.strip()]
    results_tsv = output_dir / "results.tsv"
    commit = _short_commit()
    history: list[dict] = []

    print(f"[init] running baseline: {algorithms}")
    baseline_adjs = []
    for alg in algorithms:
        r = run_algorithm(alg, df, columns, args.pc_alpha, args.indep_test, args.score_type)
        if "adj_matrix" in r:
            baseline_adjs.append(np.array(r["adj_matrix"]))
            print(f"  {alg}: {_num_edges(np.array(r['adj_matrix']))} edges")
        else:
            print(f"  {alg}: {r.get('error')}")

    if not baseline_adjs:
        print("[error] no baseline algorithm succeeded; aborting")
        return

    current_adj = baseline_adjs[0]
    for extra in baseline_adjs[1:]:
        current_adj = _merge_adjacency(current_adj, extra)

    m = _metrics(current_adj, true_adj)
    history.append({"iteration": 0, "metrics": m})
    _log_results_row(results_tsv, commit, 0, m, "keep",
                      f"baseline: {'+'.join(algorithms)}")

    # Save initial viz
    try:
        cp.visualize_dag(current_adj, columns, title="Iteration 0 (baseline)",
                         save_path=str(output_dir / "dag_iter_00.png"))
    except Exception as e:
        print(f"[warn] viz failed: {e}")

    print(f"[iter 0] metrics={m}")

    # 8. Iterative refinement
    best_adj = current_adj.copy()
    best_metric = m.get("shd")
    best_f1 = m.get("skeleton_f1") or 0.0

    for it in range(1, args.max_iter + 1):
        if llm is None:
            # Non-LLM fallback: resample with different alpha values
            alpha = max(0.01, args.pc_alpha * (0.8 ** it))
            r = run_algorithm("pc", df, columns, alpha, args.indep_test, args.score_type)
            if "adj_matrix" in r:
                current_adj = np.array(r["adj_matrix"])
            desc = f"pc alpha={alpha:.4f} (no-llm)"
        else:
            current_adj, tool_log, final_text = run_llm_refinement(
                llm, tools, it, match_result, columns, current_adj, m, history,
                output_dir, nx_graph=ontology.get("nx_graph"))
            desc = f"llm-refined (tools={len(tool_log)})"

        m = _metrics(current_adj, true_adj)
        history.append({"iteration": it, "metrics": m})

        status = "keep"
        if true_adj is not None and best_metric is not None:
            if m["shd"] is None or m["shd"] > best_metric:
                status = "discard"
            else:
                best_metric = m["shd"]
                best_adj = current_adj.copy()
        else:
            # Without ground truth, prefer the answer with more directed edges
            # (still respecting ontology constraints loosely)
            if m.get("num_edges", 0) > 0:
                best_adj = current_adj.copy()

        _log_results_row(results_tsv, commit, it, m, status, desc)
        try:
            cp.visualize_dag(current_adj, columns,
                              title=f"Iteration {it}",
                              save_path=str(output_dir / f"dag_iter_{it:02d}.png"))
        except Exception as e:
            print(f"[warn] viz failed at iter {it}: {e}")

        print(f"[iter {it}] metrics={m} status={status}")

    # 9. Progress plot + summary
    try:
        cp.plot_iteration_progress(
            [{"iteration": h["iteration"], **h["metrics"]} for h in history],
            save_path=str(output_dir / "progress.png"))
    except Exception as e:
        print(f"[warn] progress plot failed: {e}")

    elapsed = time.time() - t0
    final_m = history[-1]["metrics"]
    print("\n---")
    print(f"shd:              {final_m.get('shd')}")
    print(f"skeleton_f1:      {final_m.get('skeleton_f1')}")
    print(f"num_edges:        {final_m.get('num_edges')}")
    print(f"num_iterations:   {len(history)}")
    print(f"elapsed_seconds:  {elapsed:.1f}")
    print(f"output_dir:       {output_dir}")

    # Save best DAG
    np.save(output_dir / "best_dag.npy", best_adj)
    with (output_dir / "summary.json").open("w") as f:
        json.dump({
            "columns": columns,
            "final_metrics": final_m,
            "num_iterations": len(history),
            "elapsed_seconds": elapsed,
            "algorithms": algorithms,
            "pc_alpha": args.pc_alpha,
            "indep_test": args.indep_test,
            "score_type": args.score_type,
            "best_dag_path": str(output_dir / "best_dag.npy"),
        }, f, indent=2, default=str)


if __name__ == "__main__":
    main()
