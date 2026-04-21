"""
causal_prepare.py — Fixed utilities for causal discovery autoresearch.

Not modified by the agent. Provides:
- Ontology loading (TriG/Turtle via rdflib, NetworkX graphs)
- Data-ontology matching (exact + fuzzy)
- Tool generation from ontology
- LocalLLMClient (OpenAI-compatible, LMStudio/Ollama)
- Metrics: SHD, skeleton F1, arrow F1
- Visualization: DAG, CPDAG, iteration progress
"""

from __future__ import annotations

import difflib
import json
import os
import re
from pathlib import Path
from typing import Any, Callable

import matplotlib.pyplot as plt
import networkx as nx
import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Ontology loading
# ---------------------------------------------------------------------------
def _label_for_uri(uri: str) -> str:
    """Derive a human-readable label from a URI."""
    if not isinstance(uri, str):
        return str(uri)
    frag = re.split(r"[#/]", uri.strip())[-1]
    return frag or uri


def _build_nx_raw_summary(g: "nx.Graph | None") -> dict:
    """Inspect the actual graph and return a format-agnostic summary.

    Does not assume any attribute names — reports what's actually present.
    """
    if g is None:
        return {
            "node_count": 0,
            "edge_count": 0,
            "node_attribute_keys": [],
            "edge_attribute_keys": [],
            "sample_nodes": [],
            "sample_edges": [],
            "is_directed": False,
        }

    node_attr_keys: set[str] = set()
    edge_attr_keys: set[str] = set()
    for _, attrs in g.nodes(data=True):
        node_attr_keys.update(attrs.keys())
    for _, _, attrs in g.edges(data=True):
        edge_attr_keys.update(attrs.keys())

    sample_nodes = []
    for nid, attrs in list(g.nodes(data=True))[:5]:
        sample_nodes.append({"node_id": str(nid), "attrs": dict(attrs)})

    sample_edges = []
    for u, v, attrs in list(g.edges(data=True))[:5]:
        sample_edges.append({"source": str(u), "target": str(v), "attrs": dict(attrs)})

    return {
        "node_count": g.number_of_nodes(),
        "edge_count": g.number_of_edges(),
        "node_attribute_keys": sorted(node_attr_keys),
        "edge_attribute_keys": sorted(edge_attr_keys),
        "sample_nodes": sample_nodes,
        "sample_edges": sample_edges,
        "is_directed": g.is_directed(),
    }


def load_ontology(trig_paths: list[str] | None = None,
                  nx_paths: list[str] | None = None) -> dict:
    """Load ontology from RDF (.ttl/.trig) and NetworkX (.graphml/.gexf/.json) files.

    The NetworkX graph is preserved verbatim — all original node/edge attributes
    are kept intact, and no property names are assumed. Inspect via the returned
    `nx_raw_summary` dict (built by iterating the actual graph).

    Returns a dict with keys: entities, relations, nx_graph, rdf_graph,
    raw_triples, nx_raw_summary.
    """
    trig_paths = list(trig_paths or [])
    nx_paths = list(nx_paths or [])

    entities: dict[str, dict] = {}
    relations: list[dict] = []
    raw_triples: list[tuple] = []
    rdf_graph = None

    # RDF
    if trig_paths:
        try:
            import rdflib
            from rdflib.namespace import RDF, RDFS, OWL

            g = rdflib.Graph()
            for p in trig_paths:
                p = str(p)
                fmt = None
                if p.endswith(".trig"):
                    fmt = "trig"
                elif p.endswith(".ttl"):
                    fmt = "turtle"
                elif p.endswith(".nt"):
                    fmt = "nt"
                elif p.endswith(".jsonld") or p.endswith(".json-ld"):
                    fmt = "json-ld"
                try:
                    if fmt:
                        g.parse(p, format=fmt)
                    else:
                        g.parse(p)
                except Exception as e:
                    print(f"[ontology] failed to parse {p}: {e}")

            rdf_graph = g
            # Collect subjects as entities
            label_map: dict[str, str] = {}
            for s, _, o in g.triples((None, RDFS.label, None)):
                label_map[str(s)] = str(o)

            # Types
            type_map: dict[str, str] = {}
            for s, _, o in g.triples((None, RDF.type, None)):
                type_map[str(s)] = _label_for_uri(str(o))

            subjects = set()
            for s, p, o in g:
                subjects.add(str(s))
                raw_triples.append((str(s), str(p), str(o)))

            for s in subjects:
                uri = s
                label = label_map.get(uri, _label_for_uri(uri))
                etype = type_map.get(uri, "Resource")
                entities[uri] = {
                    "uri": uri,
                    "label": label,
                    "type": etype,
                    "properties": {},
                }

            # Relations: any triple whose predicate isn't a label/type and whose
            # object is a URI-like resource also present as a subject or class.
            skip_preds = {str(RDFS.label), str(RDF.type), str(RDFS.comment)}
            for s, p, o in raw_triples:
                if p in skip_preds:
                    continue
                # Only keep resource→resource relations
                if not (isinstance(o, str) and (o.startswith("http") or o in entities)):
                    continue
                if o not in entities:
                    # Create entity for known resource objects
                    if o.startswith("http"):
                        entities[o] = {
                            "uri": o,
                            "label": _label_for_uri(o),
                            "type": "Resource",
                            "properties": {},
                        }
                    else:
                        continue
                relations.append({
                    "source": s,
                    "target": o,
                    "label": _label_for_uri(p),
                    "type": p,
                })
        except ImportError:
            print("[ontology] rdflib not installed; skipping RDF parsing")

    # NetworkX
    nx_graph = None
    for p in nx_paths:
        p = str(p)
        g: nx.Graph | None = None
        try:
            if p.endswith(".graphml"):
                g = nx.read_graphml(p)
            elif p.endswith(".gexf"):
                g = nx.read_gexf(p)
            elif p.endswith(".json"):
                with open(p) as f:
                    data = json.load(f)
                try:
                    g = nx.node_link_graph(data)
                except Exception:
                    g = nx.DiGraph()
                    for n in data.get("nodes", []):
                        if isinstance(n, dict):
                            g.add_node(n.get("id", n.get("label")), **{k: v for k, v in n.items() if k != "id"})
                        else:
                            g.add_node(n)
                    for e in data.get("edges", data.get("links", [])):
                        if isinstance(e, dict):
                            g.add_edge(e.get("source"), e.get("target"),
                                       **{k: v for k, v in e.items() if k not in ("source", "target")})
                        else:
                            g.add_edge(*e)
        except Exception as e:
            print(f"[ontology] failed to load nx graph {p}: {e}")
            continue

        if g is None:
            continue

        # Merge into combined graph — keep raw attributes verbatim.
        if nx_graph is None:
            nx_graph = nx.DiGraph() if g.is_directed() else nx.DiGraph(g)
            if not g.is_directed():
                # Treat undirected edges as bidirectional
                for u, v, d in g.edges(data=True):
                    nx_graph.add_edge(u, v, **d)
                    nx_graph.add_edge(v, u, **d)
            else:
                nx_graph.add_nodes_from(g.nodes(data=True))
                nx_graph.add_edges_from(g.edges(data=True))
        else:
            nx_graph.add_nodes_from(g.nodes(data=True))
            nx_graph.add_edges_from(g.edges(data=True))

        # Populate RDF-compatible `entities` list using only raw attrs —
        # no assumed property names. The agent explores the raw graph via
        # introspection tools, not this list.
        for n, attrs in g.nodes(data=True):
            key = str(n)
            if key not in entities:
                entities[key] = {
                    "uri": key,
                    "properties": dict(attrs),
                }
            else:
                entities[key]["properties"].update(attrs)

        # Relations list stays for RDF-compat callers, but we do not invent
        # a label/type when the raw edge has none.
        for u, v, attrs in g.edges(data=True):
            rel = {"source": str(u), "target": str(v)}
            rel.update(dict(attrs))
            relations.append(rel)

    # Build nx_graph from RDF if missing
    if nx_graph is None and (entities or relations):
        nx_graph = nx.DiGraph()
        for uri, ent in entities.items():
            nx_graph.add_node(uri, **{k: v for k, v in ent.items() if k != "properties"})
        for rel in relations:
            edge_attrs = {k: v for k, v in rel.items() if k not in ("source", "target")}
            nx_graph.add_edge(rel["source"], rel["target"], **edge_attrs)

    return {
        "entities": list(entities.values()),
        "relations": relations,
        "nx_graph": nx_graph,
        "rdf_graph": rdf_graph,
        "raw_triples": raw_triples,
        "nx_raw_summary": _build_nx_raw_summary(nx_graph),
    }


# ---------------------------------------------------------------------------
# Data-ontology matching
# ---------------------------------------------------------------------------
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def match_data_to_ontology(df: pd.DataFrame, ontology: dict,
                           fuzzy_threshold: float = 0.6) -> dict:
    """Match CSV columns to ontology entities.

    Does NOT assume any specific attribute names on nodes. Searches node IDs
    and all string attribute values for matches. Returns matched_columns,
    unmatched_columns, relevant entities/relations, and a filtered subgraph.
    """
    nx_graph = ontology.get("nx_graph")
    entities = ontology.get("entities", []) or []
    relations = ontology.get("relations", []) or []

    matched: dict[str, dict] = {}
    unmatched: list[str] = []

    for col in df.columns:
        col_key = _norm(col)
        if not col_key:
            unmatched.append(col)
            continue

        best_match: dict | None = None
        best_ratio = 0.0

        # Search RDF entities (URI-fragment + any string-valued property).
        for ent in entities:
            candidates = [_label_for_uri(ent.get("uri", ""))]
            # Fall back to raw label field if a loader happened to set one,
            # but do not require it.
            if isinstance(ent.get("label"), str):
                candidates.append(ent["label"])
            for v in (ent.get("properties") or {}).values():
                if isinstance(v, (str, int, float)):
                    candidates.append(str(v))
            for cand in candidates:
                if not cand:
                    continue
                ratio = difflib.SequenceMatcher(None, col_key, _norm(cand)).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_match = {"source": "rdf", "entity": ent}

        # Search NetworkX nodes — check node ID AND all attribute values.
        if nx_graph is not None:
            for node_id, attrs in nx_graph.nodes(data=True):
                candidates = [str(node_id)]
                for v in attrs.values():
                    if isinstance(v, (str, int, float)):
                        candidates.append(str(v))
                for cand in candidates:
                    ratio = difflib.SequenceMatcher(None, col_key, _norm(cand)).ratio()
                    if ratio > best_ratio:
                        best_ratio = ratio
                        best_match = {
                            "source": "nx",
                            "node_id": str(node_id),
                            "raw_attrs": dict(attrs),
                        }

        if best_match is not None and best_ratio >= fuzzy_threshold:
            matched[col] = best_match
        else:
            unmatched.append(col)

    # Build relevant subgraph from matched nx nodes
    matched_node_ids = {
        v["node_id"] for v in matched.values() if v.get("source") == "nx"
    }
    matched_rdf_uris = {
        v["entity"].get("uri") for v in matched.values() if v.get("source") == "rdf"
    }
    matched_rdf_uris.discard(None)

    subgraph = nx.DiGraph()
    if nx_graph is not None:
        for node_id in matched_node_ids:
            if node_id in nx_graph:
                subgraph.add_node(node_id, **dict(nx_graph.nodes[node_id]))
        for u, v, d in nx_graph.edges(data=True):
            if str(u) in matched_node_ids and str(v) in matched_node_ids:
                subgraph.add_edge(u, v, **d)

    # Relevant relations: keep entries whose endpoints both appear in matches
    # (either nx node ids or rdf uris).
    all_matched_ids = matched_node_ids | matched_rdf_uris
    relevant_relations = [
        r for r in relations
        if r.get("source") in all_matched_ids and r.get("target") in all_matched_ids
    ]
    relevant_entities = [
        v["entity"] for v in matched.values() if v.get("source") == "rdf"
    ]

    return {
        "matched_columns": matched,
        "unmatched_columns": unmatched,
        "relevant_entities": relevant_entities,
        "relevant_relations": relevant_relations,
        "relevant_subgraph": subgraph,
    }


# ---------------------------------------------------------------------------
# Tool generation
# ---------------------------------------------------------------------------
def _safe_numeric(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    sub = df[cols].copy()
    for c in cols:
        sub[c] = pd.to_numeric(sub[c], errors="coerce")
    return sub.dropna()


def _correlation(df: pd.DataFrame, a: str, b: str) -> dict:
    sub = _safe_numeric(df, [a, b])
    if len(sub) < 3:
        return {"pearson": None, "spearman": None, "n": len(sub),
                "error": "insufficient numeric data"}
    pearson = float(sub[a].corr(sub[b], method="pearson"))
    spearman = float(sub[a].corr(sub[b], method="spearman"))
    return {"pearson": pearson, "spearman": spearman, "n": int(len(sub))}


def _partial_correlation(df: pd.DataFrame, a: str, b: str, conditioning: list[str]) -> dict:
    cols = [a, b] + list(conditioning or [])
    sub = _safe_numeric(df, cols)
    if len(sub) < max(5, len(cols) + 1):
        return {"partial_corr": None, "n": len(sub), "error": "insufficient data"}
    if not conditioning:
        return {"partial_corr": float(sub[a].corr(sub[b])), "n": int(len(sub))}
    try:
        from sklearn.linear_model import LinearRegression
        X = sub[conditioning].values
        ra = sub[a].values - LinearRegression().fit(X, sub[a].values).predict(X)
        rb = sub[b].values - LinearRegression().fit(X, sub[b].values).predict(X)
        pc = float(np.corrcoef(ra, rb)[0, 1])
        return {"partial_corr": pc, "n": int(len(sub))}
    except Exception as e:
        return {"partial_corr": None, "n": int(len(sub)), "error": str(e)}


def _fisher_z_test(df: pd.DataFrame, x: str, y: str, z: list[str] | None = None) -> dict:
    cols = [x, y] + list(z or [])
    sub = _safe_numeric(df, cols)
    n = len(sub)
    if n < max(5, len(cols) + 2):
        return {"p_value": None, "statistic": None, "n": n, "error": "insufficient data"}
    pc = _partial_correlation(df, x, y, z or [])
    r = pc.get("partial_corr")
    if r is None or abs(r) >= 1:
        return {"p_value": None, "statistic": None, "n": n,
                "error": pc.get("error", "degenerate correlation")}
    from math import atanh, sqrt
    from scipy.stats import norm
    k = len(z or [])
    stat = sqrt(max(n - k - 3, 1)) * atanh(r)
    p = 2 * (1 - norm.cdf(abs(stat)))
    return {"p_value": float(p), "statistic": float(stat), "partial_corr": float(r),
            "n": int(n), "independent_at_0.05": bool(p > 0.05)}


def _variable_stats(df: pd.DataFrame, col: str) -> dict:
    s = pd.to_numeric(df[col], errors="coerce").dropna()
    if len(s) == 0:
        return {"n": 0, "error": "no numeric data"}
    from scipy import stats as sstats
    try:
        shapiro_stat, shapiro_p = sstats.shapiro(s.sample(min(len(s), 500), random_state=0))
    except Exception:
        shapiro_stat, shapiro_p = float("nan"), float("nan")
    return {
        "n": int(len(s)),
        "mean": float(s.mean()),
        "std": float(s.std()),
        "min": float(s.min()),
        "max": float(s.max()),
        "median": float(s.median()),
        "shapiro_stat": float(shapiro_stat),
        "shapiro_p": float(shapiro_p),
        "approx_normal_at_0.05": bool(shapiro_p > 0.05),
    }


def _run_pc(df: pd.DataFrame, columns: list[str], alpha: float = 0.05,
            indep_test: str = "fisherz") -> dict:
    from causallearn.search.ConstraintBased.PC import pc
    cols = list(columns) if columns else list(df.columns)
    sub = _safe_numeric(df, cols)
    if len(sub) < 5:
        return {"error": "insufficient data", "columns": cols}
    data = sub.values.astype(float)
    cg = pc(data, alpha, indep_test)
    # Adjacency: causal-learn encodes i→j as adj[i,j]=-1, adj[j,i]=1
    try:
        adj = cg.G.graph
    except AttributeError:
        adj = np.array(cg.G)
    adj = np.asarray(adj)
    return {
        "columns": cols,
        "alpha": float(alpha),
        "indep_test": indep_test,
        "adj_matrix": adj.tolist(),
        "n": int(len(sub)),
    }


def _run_ges(df: pd.DataFrame, columns: list[str], score: str = "local_score_BIC") -> dict:
    from causallearn.search.ScoreBased.GES import ges
    cols = list(columns) if columns else list(df.columns)
    sub = _safe_numeric(df, cols)
    if len(sub) < 5:
        return {"error": "insufficient data", "columns": cols}
    data = np.ascontiguousarray(sub.values.astype(np.float64))
    record = None
    last_err = None
    for attempt in (lambda: ges(data, score_func=score),
                    lambda: ges(data),
                    lambda: ges(data, score_func="local_score_BIC_from_cov")):
        try:
            record = attempt()
            break
        except Exception as e:
            last_err = e
    if record is None:
        return {"error": f"GES failed: {last_err}", "columns": cols}
    try:
        adj = record["G"].graph
    except Exception:
        adj = np.array(record.get("G"))
    adj = np.asarray(adj)
    return {"columns": cols, "score": score, "adj_matrix": adj.tolist(),
            "n": int(len(sub))}


def _run_lingam(df: pd.DataFrame, columns: list[str]) -> dict:
    cols = list(columns) if columns else list(df.columns)
    sub = _safe_numeric(df, cols)
    if len(sub) < 10:
        return {"error": "insufficient data", "columns": cols}
    try:
        from causallearn.search.FCMBased.lingam import DirectLiNGAM
    except ImportError:
        return {"error": "DirectLiNGAM not available"}
    model = DirectLiNGAM()
    model.fit(sub.values.astype(float))
    # adjacency_matrix_: weight[i,j] = effect of j on i; convert to i→j encoding
    w = np.asarray(model.adjacency_matrix_)
    p = w.shape[0]
    adj = np.zeros((p, p), dtype=int)
    thresh = 1e-6
    for i in range(p):
        for j in range(p):
            if i != j and abs(w[i, j]) > thresh:
                # j -> i
                adj[j, i] = -1
                adj[i, j] = 1
    return {"columns": cols, "adj_matrix": adj.tolist(),
            "weights": w.tolist(), "n": int(len(sub))}


def _plot_dag_tool(adj_matrix, node_names, title="Causal DAG", save_path=None):
    fig = visualize_dag(np.array(adj_matrix), node_names, title=title, save_path=save_path)
    return {"saved": save_path, "figure_size": fig.get_size_inches().tolist()}


def _matched_id_to_col(matched: dict) -> dict:
    """Build a map from ontology identifier (nx node_id or rdf uri) to CSV column."""
    out: dict = {}
    for col, info in matched.items():
        if not isinstance(info, dict):
            continue
        if info.get("source") == "nx" and "node_id" in info:
            out[info["node_id"]] = col
        elif info.get("source") == "rdf":
            ent = info.get("entity", {}) or {}
            if ent.get("uri"):
                out[ent["uri"]] = col
        elif "uri" in info:  # legacy shape
            out[info["uri"]] = col
    return out


def _get_neighbors(g, node_id, direction="both"):
    if node_id not in g:
        return {"error": f"node {node_id!r} not found"}
    result: dict = {}
    if direction in ("successors", "both"):
        if g.is_directed():
            result["successors"] = [
                {"node_id": str(v), "edge_attrs": dict(d)}
                for v, d in g[node_id].items()
            ]
        else:
            result["successors"] = []
    if direction in ("predecessors", "both") and g.is_directed():
        result["predecessors"] = [
            {"node_id": str(u), "edge_attrs": dict(d)}
            for u, d in g.pred[node_id].items()
        ]
    if not g.is_directed():
        # For undirected graphs, expose neighbors under a neutral key too.
        result["neighbors"] = [
            {"node_id": str(v), "edge_attrs": dict(d)}
            for v, d in g[node_id].items()
        ]
    return result


def _search_graph_nodes(g, query):
    query_lower = str(query).lower()
    matches = []
    for node_id, attrs in g.nodes(data=True):
        node_str = str(node_id).lower()
        try:
            attrs_str = json.dumps(attrs, default=str).lower()
        except Exception:
            attrs_str = str(attrs).lower()
        if query_lower in node_str or query_lower in attrs_str:
            matches.append({"node_id": str(node_id), "attrs": dict(attrs)})
    return {"matches": matches[:20], "total_matches": len(matches)}


def _ontology_constraint_check(adj_matrix, columns: list[str],
                                match_result: dict) -> dict:
    """Check whether discovered edges align with ontology relations."""
    adj = np.array(adj_matrix)
    matched = match_result.get("matched_columns", {})
    relations = match_result.get("relevant_relations", [])
    # Build id→column covering both nx and rdf match shapes.
    uri_to_col = _matched_id_to_col(matched)

    ontology_edges: set[tuple[str, str]] = set()
    for r in relations:
        if r["source"] in uri_to_col and r["target"] in uri_to_col:
            ontology_edges.add((uri_to_col[r["source"]], uri_to_col[r["target"]]))

    p = len(columns)
    discovered: set[tuple[str, str]] = set()
    for i in range(p):
        for j in range(p):
            if i == j:
                continue
            # i→j when adj[i,j]==-1 and adj[j,i]==1
            if adj[i, j] == -1 and adj[j, i] == 1:
                discovered.add((columns[i], columns[j]))

    supported = discovered & ontology_edges
    contradicting = {(b, a) for (a, b) in discovered if (b, a) in ontology_edges}
    missing = ontology_edges - discovered

    return {
        "supported_edges": sorted(supported),
        "contradicting_edges": sorted(contradicting),
        "ontology_edges_missing": sorted(missing),
        "n_ontology_edges": len(ontology_edges),
        "n_discovered_edges": len(discovered),
    }


def generate_tools_from_ontology(match_result: dict, df: pd.DataFrame,
                                 nx_graph: "nx.Graph | None" = None) -> list[dict]:
    """Generate callable tool dicts grounded in ontology + CSV columns.

    If `nx_graph` is provided, graph-introspection tools are added so the LLM
    can explore the ontology at runtime without assuming any property format.
    """
    matched = match_result.get("matched_columns", {})
    relations = match_result.get("relevant_relations", [])
    grounding_summary = (
        f"Matched {len(matched)}/{len(df.columns)} columns to ontology; "
        f"{len(relations)} relevant ontology relations."
    )
    all_columns = list(df.columns)

    def _grounding(cols: list[str] | None = None) -> str:
        if not cols:
            return grounding_summary
        bits = []
        for c in cols:
            if c in matched:
                info = matched[c]
                if isinstance(info, dict) and info.get("source") == "nx":
                    bits.append(f"{c}↔nx_node_id={info.get('node_id')}")
                elif isinstance(info, dict) and info.get("source") == "rdf":
                    ent = info.get("entity", {}) or {}
                    bits.append(f"{c}↔rdf_uri={_label_for_uri(ent.get('uri',''))}")
                else:
                    bits.append(f"{c}↔{info}")
            else:
                bits.append(f"{c} (unmapped)")
        return "; ".join(bits)

    tools: list[dict] = [
        {
            "name": "correlation_analysis",
            "description": (
                "Pearson and Spearman correlation between two columns. "
                f"Columns: {all_columns}. Ontology context: {grounding_summary}."
            ),
            "function": lambda col_a, col_b, _df=df: {
                **_correlation(_df, col_a, col_b),
                "grounding": _grounding([col_a, col_b]),
            },
            "input_schema": {
                "type": "object",
                "properties": {
                    "col_a": {"type": "string", "enum": all_columns},
                    "col_b": {"type": "string", "enum": all_columns},
                },
                "required": ["col_a", "col_b"],
            },
            "ontology_grounding": grounding_summary,
        },
        {
            "name": "conditional_independence_test",
            "description": "Fisher-Z conditional independence test for X ⟂ Y | Z.",
            "function": lambda X, Y, Z=None, _df=df: {
                **_fisher_z_test(_df, X, Y, Z or []),
                "grounding": _grounding([X, Y] + (Z or [])),
            },
            "input_schema": {
                "type": "object",
                "properties": {
                    "X": {"type": "string", "enum": all_columns},
                    "Y": {"type": "string", "enum": all_columns},
                    "Z": {"type": "array", "items": {"type": "string", "enum": all_columns}},
                },
                "required": ["X", "Y"],
            },
            "ontology_grounding": grounding_summary,
        },
        {
            "name": "partial_correlation",
            "description": "Partial correlation between col_a and col_b given a conditioning set.",
            "function": lambda col_a, col_b, conditioning_set=None, _df=df: {
                **_partial_correlation(_df, col_a, col_b, conditioning_set or []),
                "grounding": _grounding([col_a, col_b] + (conditioning_set or [])),
            },
            "input_schema": {
                "type": "object",
                "properties": {
                    "col_a": {"type": "string", "enum": all_columns},
                    "col_b": {"type": "string", "enum": all_columns},
                    "conditioning_set": {"type": "array",
                                           "items": {"type": "string", "enum": all_columns}},
                },
                "required": ["col_a", "col_b"],
            },
            "ontology_grounding": grounding_summary,
        },
        {
            "name": "run_pc_algorithm",
            "description": "PC algorithm (causal-learn) on the provided columns; returns adjacency.",
            "function": lambda columns=None, alpha=0.05, indep_test="fisherz", _df=df: _run_pc(
                _df, columns or all_columns, alpha, indep_test),
            "input_schema": {
                "type": "object",
                "properties": {
                    "columns": {"type": "array", "items": {"type": "string", "enum": all_columns}},
                    "alpha": {"type": "number"},
                    "indep_test": {"type": "string", "enum": ["fisherz", "chisq", "gsq", "kci"]},
                },
            },
            "ontology_grounding": grounding_summary,
        },
        {
            "name": "run_ges_algorithm",
            "description": "GES score-based search (causal-learn); returns CPDAG adjacency.",
            "function": lambda columns=None, score="local_score_BIC", _df=df: _run_ges(
                _df, columns or all_columns, score),
            "input_schema": {
                "type": "object",
                "properties": {
                    "columns": {"type": "array", "items": {"type": "string", "enum": all_columns}},
                    "score": {"type": "string"},
                },
            },
            "ontology_grounding": grounding_summary,
        },
        {
            "name": "run_lingam",
            "description": "DirectLiNGAM — recovers a unique DAG assuming non-Gaussian noise.",
            "function": lambda columns=None, _df=df: _run_lingam(_df, columns or all_columns),
            "input_schema": {
                "type": "object",
                "properties": {
                    "columns": {"type": "array", "items": {"type": "string", "enum": all_columns}},
                },
            },
            "ontology_grounding": grounding_summary,
        },
        {
            "name": "variable_stats",
            "description": "Descriptive statistics and Shapiro-Wilk normality test for one column.",
            "function": lambda column, _df=df: {
                **_variable_stats(_df, column),
                "grounding": _grounding([column]),
            },
            "input_schema": {
                "type": "object",
                "properties": {"column": {"type": "string", "enum": all_columns}},
                "required": ["column"],
            },
            "ontology_grounding": grounding_summary,
        },
        {
            "name": "plot_dag",
            "description": "Plot an adjacency matrix as a DAG PNG.",
            "function": lambda adj_matrix, node_names, title="Causal DAG", save_path=None: _plot_dag_tool(
                adj_matrix, node_names, title, save_path),
            "input_schema": {
                "type": "object",
                "properties": {
                    "adj_matrix": {"type": "array"},
                    "node_names": {"type": "array", "items": {"type": "string"}},
                    "title": {"type": "string"},
                    "save_path": {"type": "string"},
                },
                "required": ["adj_matrix", "node_names"],
            },
            "ontology_grounding": grounding_summary,
        },
        {
            "name": "compute_shd",
            "description": "Structural Hamming Distance between estimated and true DAG adjacency.",
            "function": lambda estimated_dag, true_dag: {
                "shd": int(compute_shd(np.array(estimated_dag), np.array(true_dag)))
            },
            "input_schema": {
                "type": "object",
                "properties": {
                    "estimated_dag": {"type": "array"},
                    "true_dag": {"type": "array"},
                },
                "required": ["estimated_dag", "true_dag"],
            },
            "ontology_grounding": grounding_summary,
        },
        {
            "name": "ontology_constraint_check",
            "description": "Check discovered DAG edges against ontology relations.",
            "function": lambda adj_matrix, columns, _match=match_result: _ontology_constraint_check(
                adj_matrix, columns, _match),
            "input_schema": {
                "type": "object",
                "properties": {
                    "adj_matrix": {"type": "array"},
                    "columns": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["adj_matrix", "columns"],
            },
            "ontology_grounding": grounding_summary,
        },
    ]

    # Graph introspection tools — exposed only when an nx_graph is given.
    # The agent uses these to discover the graph structure without assuming
    # any property names.
    if nx_graph is not None:
        tools.append({
            "name": "graph_summary",
            "description": (
                "Summarize the NetworkX ontology graph: node/edge counts, all "
                "attribute keys that actually exist, and sample nodes/edges with "
                "their raw attributes. Call this first to understand the graph "
                "structure before assuming any property names."
            ),
            "function": (lambda _g=nx_graph: _build_nx_raw_summary(_g)),
            "input_schema": {"type": "object", "properties": {}},
            "ontology_grounding": grounding_summary,
        })
        tools.append({
            "name": "get_node_attributes",
            "description": (
                "Get all attributes of a specific node in the ontology graph "
                "by its node ID."
            ),
            "function": (lambda node_id, _g=nx_graph: (
                dict(_g.nodes[node_id]) if node_id in _g
                else {"error": f"node {node_id!r} not found"}
            )),
            "input_schema": {
                "type": "object",
                "properties": {"node_id": {"type": "string"}},
                "required": ["node_id"],
            },
            "ontology_grounding": grounding_summary,
        })
        tools.append({
            "name": "get_node_neighbors",
            "description": (
                "Get all neighbors of a node in the ontology graph, with edge "
                "attributes. Use direction='both' to get predecessors and "
                "successors."
            ),
            "function": (lambda node_id, direction="both", _g=nx_graph:
                         _get_neighbors(_g, node_id, direction)),
            "input_schema": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string"},
                    "direction": {
                        "type": "string",
                        "enum": ["successors", "predecessors", "both"],
                    },
                },
                "required": ["node_id"],
            },
            "ontology_grounding": grounding_summary,
        })
        tools.append({
            "name": "search_graph_nodes",
            "description": (
                "Search ontology graph nodes where any attribute value contains "
                "the query string (case-insensitive). Use this to find nodes "
                "related to a data column name without assuming attribute names."
            ),
            "function": (lambda query, _g=nx_graph: _search_graph_nodes(_g, query)),
            "input_schema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            "ontology_grounding": grounding_summary,
        })
        tools.append({
            "name": "list_all_node_ids",
            "description": (
                "List all node IDs in the ontology graph. Use offset/limit for "
                "large graphs."
            ),
            "function": (lambda offset=0, limit=50, _g=nx_graph: {
                "node_ids": [str(n) for n in list(_g.nodes())[offset:offset + limit]],
                "total": _g.number_of_nodes(),
            }),
            "input_schema": {
                "type": "object",
                "properties": {
                    "offset": {"type": "integer"},
                    "limit": {"type": "integer"},
                },
                "properties_required": [],
            },
            "ontology_grounding": grounding_summary,
        })

    # Ontology-grounded relation-specific tools (one per matched relation, up to 20)
    uri_to_col = _matched_id_to_col(matched)
    rel_count = 0
    for rel in relations:
        if rel_count >= 20:
            break
        src_col = uri_to_col.get(rel.get("source"))
        tgt_col = uri_to_col.get(rel.get("target"))
        if not src_col or not tgt_col:
            continue
        rel_label = rel.get("label") or rel.get("type") or "related_to"
        name = f"test_relation_{_norm(rel_label)}_{_norm(src_col)}_{_norm(tgt_col)}"[:64]

        def _make_rel_tool(sc=src_col, tc=tgt_col, rl=rel_label):
            def _fn(_df=df):
                corr = _correlation(_df, sc, tc)
                fz = _fisher_z_test(_df, sc, tc, [])
                return {"relation": rl, "source": sc, "target": tc,
                        "correlation": corr, "marginal_independence_test": fz}
            return _fn

        tools.append({
            "name": name,
            "description": (
                f"Ontology relation: {src_col} --[{rel_label}]--> {tgt_col}. "
                "Runs correlation + marginal Fisher-Z to assess the claim."
            ),
            "function": _make_rel_tool(),
            "input_schema": {"type": "object", "properties": {}},
            "ontology_grounding": f"{src_col} [{rel_label}] {tgt_col}",
        })
        rel_count += 1

    return tools


def tools_to_openai_schema(tools: list[dict]) -> list[dict]:
    """Convert tool dicts to OpenAI function-calling schema."""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t.get("input_schema", {"type": "object", "properties": {}}),
            },
        }
        for t in tools
    ]


# ---------------------------------------------------------------------------
# LocalLLMClient
# ---------------------------------------------------------------------------
class LocalLLMClient:
    """OpenAI-compatible client for LMStudio / Ollama.

    Uses the `openai` SDK pointed at a local base_url.
    """

    DEFAULTS = {
        "lmstudio": "http://localhost:1234/v1",
        "ollama": "http://localhost:11434/v1",
    }

    def __init__(self, backend: str = "ollama", model: str = "gemma3:27b",
                 base_url: str | None = None, temperature: float = 0.7,
                 api_key: str = "ollama", timeout: float = 120.0):
        from openai import OpenAI
        backend = backend.lower()
        if base_url is None:
            base_url = self.DEFAULTS.get(backend)
            if base_url is None:
                raise ValueError(f"Unknown backend {backend}; supply base_url explicitly.")
        self.backend = backend
        self.model = model
        self.base_url = base_url
        self.temperature = temperature
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)

    def chat(self, messages: list[dict], **kwargs) -> str:
        temperature = kwargs.pop("temperature", self.temperature)
        resp = self.client.chat.completions.create(
            model=kwargs.pop("model", self.model),
            messages=messages,
            temperature=temperature,
            **kwargs,
        )
        return resp.choices[0].message.content or ""

    def chat_with_tools(self, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        """Ask the model using OpenAI-format tools. Returns a dict with keys:
           content, tool_calls (list of {name, arguments})."""
        openai_tools = tools if (tools and tools[0].get("type") == "function") else tools_to_openai_schema(tools)
        temperature = kwargs.pop("temperature", self.temperature)
        try:
            resp = self.client.chat.completions.create(
                model=kwargs.pop("model", self.model),
                messages=messages,
                tools=openai_tools,
                temperature=temperature,
                **kwargs,
            )
        except Exception as e:
            # Some local servers don't support tools; fall back to text
            text = self.chat(messages, temperature=temperature, **kwargs)
            return {"content": text, "tool_calls": [], "error": str(e)}

        msg = resp.choices[0].message
        tool_calls = []
        for tc in getattr(msg, "tool_calls", None) or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except Exception:
                args = {}
            tool_calls.append({"name": tc.function.name, "arguments": args,
                                "id": getattr(tc, "id", None)})
        return {"content": msg.content or "", "tool_calls": tool_calls}

    def healthcheck(self) -> bool:
        try:
            self.chat([{"role": "user", "content": "ping"}], max_tokens=1)
            return True
        except Exception:
            return False


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def _to_directed_edge_set(adj: np.ndarray) -> set[tuple[int, int]]:
    """Extract directed edges from a causal-learn encoded adjacency.

    Returns set of (i, j) with i → j. Undirected edges (±1/±1 mismatch or 1/1)
    are NOT returned as directed — handled by skeleton logic separately.
    """
    adj = np.asarray(adj)
    p = adj.shape[0]
    edges: set[tuple[int, int]] = set()
    for i in range(p):
        for j in range(p):
            if i == j:
                continue
            if adj[i, j] == -1 and adj[j, i] == 1:
                edges.add((i, j))
    return edges


def _to_skeleton_edge_set(adj: np.ndarray) -> set[frozenset]:
    adj = np.asarray(adj)
    p = adj.shape[0]
    edges: set[frozenset] = set()
    for i in range(p):
        for j in range(i + 1, p):
            if adj[i, j] != 0 or adj[j, i] != 0:
                edges.add(frozenset({i, j}))
    return edges


def compute_shd(est_adj: np.ndarray, true_adj: np.ndarray) -> int:
    """Structural Hamming Distance.

    Counts edges that must be added, removed, or reversed to convert the
    estimated DAG into the true DAG.
    """
    est = np.asarray(est_adj)
    true = np.asarray(true_adj)
    if est.shape != true.shape:
        raise ValueError(f"shape mismatch {est.shape} vs {true.shape}")

    est_skel = _to_skeleton_edge_set(est)
    true_skel = _to_skeleton_edge_set(true)
    est_dir = _to_directed_edge_set(est)
    true_dir = _to_directed_edge_set(true)

    missing = len(true_skel - est_skel)  # edges in true not in est
    extra = len(est_skel - true_skel)     # edges in est not in true

    reversed_count = 0
    shared_skel = est_skel & true_skel
    for edge in shared_skel:
        a, b = tuple(edge)
        in_est_ab = (a, b) in est_dir
        in_est_ba = (b, a) in est_dir
        in_true_ab = (a, b) in true_dir
        in_true_ba = (b, a) in true_dir
        # Reversed: est points one way, true the other
        if (in_est_ab and in_true_ba) or (in_est_ba and in_true_ab):
            reversed_count += 1
    return int(missing + extra + reversed_count)


def compute_skeleton_metrics(est_adj: np.ndarray, true_adj: np.ndarray) -> dict:
    est_skel = _to_skeleton_edge_set(np.asarray(est_adj))
    true_skel = _to_skeleton_edge_set(np.asarray(true_adj))
    tp = len(est_skel & true_skel)
    fp = len(est_skel - true_skel)
    fn = len(true_skel - est_skel)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {"precision": float(precision), "recall": float(recall), "f1": float(f1),
            "tp": int(tp), "fp": int(fp), "fn": int(fn)}


def compute_arrow_metrics(est_adj: np.ndarray, true_adj: np.ndarray) -> dict:
    est_dir = _to_directed_edge_set(np.asarray(est_adj))
    true_dir = _to_directed_edge_set(np.asarray(true_adj))
    tp = len(est_dir & true_dir)
    fp = len(est_dir - true_dir)
    fn = len(true_dir - est_dir)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {"precision": float(precision), "recall": float(recall), "f1": float(f1),
            "tp": int(tp), "fp": int(fp), "fn": int(fn)}


# ---------------------------------------------------------------------------
# Visualization
# ---------------------------------------------------------------------------
_TYPE_COLORS = {
    "Exposure": "#fbb4ae",
    "Disease": "#b3cde3",
    "Symptom": "#ccebc5",
    "Test": "#decbe4",
    "Demographic": "#fed9a6",
    "Node": "#cccccc",
    "Resource": "#cccccc",
}


def _node_colors(node_names: list[str], ontology_graph: nx.DiGraph | None) -> list[str]:
    colors = []
    for n in node_names:
        ntype = None
        if ontology_graph is not None and n in ontology_graph:
            ntype = ontology_graph.nodes[n].get("type")
        colors.append(_TYPE_COLORS.get(ntype, "#cccccc"))
    return colors


def visualize_dag(adj_matrix, node_names, title: str = "Causal DAG",
                  save_path: str | None = None,
                  highlight_edges: list[tuple[str, str]] | None = None,
                  ontology_graph: nx.DiGraph | None = None) -> plt.Figure:
    """Draw DAG using NetworkX + matplotlib from causal-learn adjacency."""
    adj = np.asarray(adj_matrix)
    p = adj.shape[0]
    G = nx.DiGraph()
    for name in node_names:
        G.add_node(name)

    directed_edges: list[tuple[str, str]] = []
    undirected_edges: list[tuple[str, str]] = []
    for i in range(p):
        for j in range(p):
            if i == j:
                continue
            if adj[i, j] == -1 and adj[j, i] == 1:
                directed_edges.append((node_names[i], node_names[j]))
            elif i < j and adj[i, j] != 0 and adj[j, i] != 0 and not (
                    adj[i, j] == -1 and adj[j, i] == 1) and not (
                    adj[j, i] == -1 and adj[i, j] == 1):
                undirected_edges.append((node_names[i], node_names[j]))

    fig, ax = plt.subplots(figsize=(8, 6))
    pos = nx.spring_layout(G, seed=42, k=1.2 / max(1, np.sqrt(p)))
    colors = _node_colors(node_names, ontology_graph)
    nx.draw_networkx_nodes(G, pos, node_size=1800, node_color=colors,
                            edgecolors="black", ax=ax)
    nx.draw_networkx_labels(G, pos, font_size=10, ax=ax)

    if directed_edges:
        nx.draw_networkx_edges(G, pos, edgelist=directed_edges, arrows=True,
                                arrowstyle="-|>", arrowsize=20, width=1.5,
                                edge_color="black", ax=ax)
    if undirected_edges:
        nx.draw_networkx_edges(G, pos, edgelist=undirected_edges, arrows=False,
                                style="dashed", width=1.3, edge_color="gray", ax=ax)
    if highlight_edges:
        nx.draw_networkx_edges(G, pos, edgelist=list(highlight_edges), arrows=True,
                                arrowstyle="-|>", arrowsize=22, width=2.5,
                                edge_color="crimson", ax=ax)

    ax.set_title(title)
    ax.set_axis_off()
    fig.tight_layout()
    if save_path:
        os.makedirs(os.path.dirname(save_path) or ".", exist_ok=True)
        fig.savefig(save_path, dpi=120, bbox_inches="tight")
    return fig


def visualize_cpdag(cpdag, node_names, title: str = "CPDAG",
                    save_path: str | None = None) -> plt.Figure:
    """Visualize a CPDAG: undirected edges as lines, directed as arrows."""
    adj = np.asarray(cpdag)
    p = adj.shape[0]
    G = nx.DiGraph()
    for name in node_names:
        G.add_node(name)

    directed = []
    undirected = []
    seen = set()
    for i in range(p):
        for j in range(p):
            if i == j:
                continue
            if adj[i, j] == -1 and adj[j, i] == 1:
                directed.append((node_names[i], node_names[j]))
            elif adj[i, j] != 0 and adj[j, i] != 0 and (adj[i, j] == adj[j, i]):
                key = frozenset({i, j})
                if key not in seen:
                    undirected.append((node_names[i], node_names[j]))
                    seen.add(key)

    fig, ax = plt.subplots(figsize=(8, 6))
    pos = nx.spring_layout(G, seed=42, k=1.2 / max(1, np.sqrt(p)))
    nx.draw_networkx_nodes(G, pos, node_size=1800, node_color="#dde6ef",
                            edgecolors="black", ax=ax)
    nx.draw_networkx_labels(G, pos, font_size=10, ax=ax)
    if directed:
        nx.draw_networkx_edges(G, pos, edgelist=directed, arrows=True,
                                arrowstyle="-|>", arrowsize=20, width=1.5,
                                edge_color="black", ax=ax)
    if undirected:
        nx.draw_networkx_edges(G, pos, edgelist=undirected, arrows=False,
                                width=1.3, edge_color="gray", style="solid", ax=ax)
    ax.set_title(title)
    ax.set_axis_off()
    fig.tight_layout()
    if save_path:
        os.makedirs(os.path.dirname(save_path) or ".", exist_ok=True)
        fig.savefig(save_path, dpi=120, bbox_inches="tight")
    return fig


def plot_iteration_progress(results_history: list[dict],
                            save_path: str | None = None) -> plt.Figure:
    """Plot SHD / F1 / edge count over iterations."""
    if not results_history:
        fig, ax = plt.subplots()
        ax.set_title("No iterations yet")
        return fig
    its = [r.get("iteration", i) for i, r in enumerate(results_history)]
    shds = [r.get("shd") for r in results_history]
    f1s = [r.get("skeleton_f1") for r in results_history]
    edges = [r.get("num_edges") for r in results_history]

    fig, axes = plt.subplots(1, 3, figsize=(15, 4))
    axes[0].plot(its, shds, marker="o", color="crimson")
    axes[0].set_title("Structural Hamming Distance")
    axes[0].set_xlabel("iteration")
    axes[0].set_ylabel("SHD (lower=better)")
    axes[0].grid(True, alpha=0.3)

    axes[1].plot(its, f1s, marker="o", color="steelblue")
    axes[1].set_title("Skeleton F1")
    axes[1].set_xlabel("iteration")
    axes[1].set_ylabel("F1 (higher=better)")
    axes[1].set_ylim(0, 1.05)
    axes[1].grid(True, alpha=0.3)

    axes[2].plot(its, edges, marker="o", color="seagreen")
    axes[2].set_title("# Edges in discovered DAG")
    axes[2].set_xlabel("iteration")
    axes[2].set_ylabel("edge count")
    axes[2].grid(True, alpha=0.3)

    fig.tight_layout()
    if save_path:
        os.makedirs(os.path.dirname(save_path) or ".", exist_ok=True)
        fig.savefig(save_path, dpi=120, bbox_inches="tight")
    return fig


# ---------------------------------------------------------------------------
# Convenience: ontology summary for LLM prompt
# ---------------------------------------------------------------------------
def summarize_ontology_for_prompt(match_result: dict,
                                  nx_graph: "nx.Graph | None" = None,
                                  max_chars: int = 2500) -> str:
    """Build ontology context string for LLM prompt.

    Does NOT assume any property names. Shows matched column → node_id
    mappings with raw attrs so the LLM sees exactly what's in the graph.
    """
    matched = match_result.get("matched_columns", {})
    unmatched = match_result.get("unmatched_columns", [])

    total = len(matched) + len(unmatched)
    lines = ["## Ontology context"]
    lines.append(
        f"Matched {len(matched)}/{total} columns to ontology nodes."
    )

    if matched:
        lines.append("\n### Column → ontology node mappings (raw — no assumed property names):")
        for col, info in matched.items():
            if isinstance(info, dict) and info.get("source") == "nx":
                lines.append(
                    f"  - '{col}' → node_id={info.get('node_id')!r}, "
                    f"raw_attrs={info.get('raw_attrs', {})}"
                )
            elif isinstance(info, dict) and info.get("source") == "rdf":
                ent = info.get("entity", {}) or {}
                lines.append(
                    f"  - '{col}' → RDF entity uri={ent.get('uri', '?')!r}, "
                    f"properties={ent.get('properties', {})}"
                )
            else:
                lines.append(f"  - '{col}' → {info}")

    if unmatched:
        lines.append(f"\nUnmatched columns (no ontology node found): {unmatched}")

    if nx_graph is not None:
        node_attr_keys: set[str] = set()
        edge_attr_keys: set[str] = set()
        for _, attrs in nx_graph.nodes(data=True):
            node_attr_keys.update(attrs.keys())
        for _, _, attrs in nx_graph.edges(data=True):
            edge_attr_keys.update(attrs.keys())
        lines.append(
            f"\n### Graph stats: {nx_graph.number_of_nodes()} nodes, "
            f"{nx_graph.number_of_edges()} edges"
        )
        lines.append(
            f"Node attribute keys present in this graph: "
            f"{sorted(node_attr_keys) or '(none)'}"
        )
        lines.append(
            f"Edge attribute keys present in this graph: "
            f"{sorted(edge_attr_keys) or '(none)'}"
        )
        lines.append(
            "\nUse tools `graph_summary`, `search_graph_nodes`, "
            "`get_node_attributes`, `get_node_neighbors` to explore the graph."
        )

    out = "\n".join(lines)
    return out[:max_chars]


__all__ = [
    "load_ontology",
    "match_data_to_ontology",
    "generate_tools_from_ontology",
    "tools_to_openai_schema",
    "LocalLLMClient",
    "compute_shd",
    "compute_skeleton_metrics",
    "compute_arrow_metrics",
    "visualize_dag",
    "visualize_cpdag",
    "plot_iteration_progress",
    "summarize_ontology_for_prompt",
]
