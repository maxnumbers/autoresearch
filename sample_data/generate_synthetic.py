"""Generate synthetic causal dataset + ontology + ground truth.

Health/medical domain, inspired by the classic Asia Bayesian network but adapted to
continuous Gaussian-noise variables so PC with Fisher-Z works out of the box.

True DAG:
    Smoking ──────► Cancer ──────► Dyspnoea ──────► Breathless
    Pollution ────► Cancer ──────► XRay

Writes:
  sample_data/synthetic_causal.csv
  sample_data/true_dag.npy
  sample_data/true_dag.png
  sample_data/synthetic_ontology.ttl
  sample_data/synthetic_graph.graphml
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))


VARIABLES = ["Smoking", "Pollution", "Cancer", "Dyspnoea", "XRay", "Breathless"]
# Causal adjacency in causal-learn encoding: adj[i,j]=-1, adj[j,i]=1 means i→j.
TRUE_EDGES = [
    ("Smoking", "Cancer"),
    ("Pollution", "Cancer"),
    ("Cancer", "Dyspnoea"),
    ("Cancer", "XRay"),
    ("Dyspnoea", "Breathless"),
]


def build_true_adj(variables: list[str], edges: list[tuple[str, str]]) -> np.ndarray:
    p = len(variables)
    idx = {v: i for i, v in enumerate(variables)}
    adj = np.zeros((p, p), dtype=int)
    for s, t in edges:
        i, j = idx[s], idx[t]
        adj[i, j] = -1
        adj[j, i] = 1
    return adj


def sample_data(n: int = 2000, seed: int = 42) -> "np.ndarray":
    rng = np.random.default_rng(seed)
    # Exogenous
    smoking = rng.normal(0, 1, n)
    pollution = rng.normal(0, 1, n)
    # Mediators / effects (linear Gaussian SEM)
    cancer = 0.8 * smoking + 0.6 * pollution + rng.normal(0, 0.7, n)
    dyspnoea = 0.9 * cancer + rng.normal(0, 0.6, n)
    xray = 1.1 * cancer + rng.normal(0, 0.5, n)
    breathless = 0.8 * dyspnoea + rng.normal(0, 0.5, n)

    return np.column_stack([smoking, pollution, cancer, dyspnoea, xray, breathless])


def write_csv(data: np.ndarray, path: Path) -> None:
    import pandas as pd
    df = pd.DataFrame(data, columns=VARIABLES)
    df.to_csv(path, index=False)


TTL = """@prefix : <http://example.org/health#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .

# --- Classes -----------------------------------------------------------------
:Exposure   a owl:Class ; rdfs:label "Exposure" .
:Disease    a owl:Class ; rdfs:label "Disease" .
:Symptom    a owl:Class ; rdfs:label "Symptom" .
:Test       a owl:Class ; rdfs:label "Test" .
:Demographic a owl:Class ; rdfs:label "Demographic" .

# --- Relevant entities (will match the CSV columns) --------------------------
:Smoking    a :Exposure ; rdfs:label "Smoking" .
:Pollution  a :Exposure ; rdfs:label "Pollution" .
:Cancer     a :Disease  ; rdfs:label "Cancer" .
:Dyspnoea   a :Symptom  ; rdfs:label "Dyspnoea" .
:XRay       a :Test     ; rdfs:label "XRay" .
:Breathless a :Symptom  ; rdfs:label "Breathless" .

# --- Causal / domain relations ----------------------------------------------
:Smoking    :causes :Cancer .
:Pollution  :causes :Cancer .
:Cancer     :causes :Dyspnoea .
:Cancer     :detectedBy :XRay .
:Dyspnoea   :causes :Breathless .

# --- Extra IRRELEVANT entities (to test the ontology filter) -----------------
:AgeGroup   a :Demographic ; rdfs:label "AgeGroup" .
:Income     a :Demographic ; rdfs:label "Income" .
:Diet       a :Exposure    ; rdfs:label "Diet" .
:Exercise   a :Exposure    ; rdfs:label "Exercise" .
:Allergy    a :Disease     ; rdfs:label "Allergy" .
:Migraine   a :Symptom     ; rdfs:label "Migraine" .
:BloodTest  a :Test        ; rdfs:label "BloodTest" .
:MRI        a :Test        ; rdfs:label "MRI" .

# A few relations involving irrelevant entities (should be filtered out)
:Diet       :causes :AgeGroup .
:AgeGroup   :causes :Allergy .
:Exercise   :causes :Migraine .
:Allergy    :detectedBy :BloodTest .
"""


def write_ttl(path: Path) -> None:
    path.write_text(TTL)


def build_ontology_nx_graph():
    import networkx as nx
    g = nx.DiGraph()
    # Relevant nodes
    for v, t in [
        ("Smoking", "Exposure"),
        ("Pollution", "Exposure"),
        ("Cancer", "Disease"),
        ("Dyspnoea", "Symptom"),
        ("XRay", "Test"),
        ("Breathless", "Symptom"),
        # Irrelevant extras
        ("AgeGroup", "Demographic"),
        ("Income", "Demographic"),
        ("Diet", "Exposure"),
        ("Exercise", "Exposure"),
        ("Allergy", "Disease"),
        ("Migraine", "Symptom"),
        ("BloodTest", "Test"),
        ("MRI", "Test"),
    ]:
        g.add_node(v, label=v, type=t)

    for s, t, lab in [
        ("Smoking", "Cancer", "causes"),
        ("Pollution", "Cancer", "causes"),
        ("Cancer", "Dyspnoea", "causes"),
        ("Cancer", "XRay", "detectedBy"),
        ("Dyspnoea", "Breathless", "causes"),
        # Noise
        ("Diet", "AgeGroup", "causes"),
        ("AgeGroup", "Allergy", "causes"),
        ("Exercise", "Migraine", "causes"),
        ("Allergy", "BloodTest", "detectedBy"),
    ]:
        g.add_edge(s, t, label=lab, type=lab)
    return g


def write_graphml(path: Path) -> None:
    import networkx as nx
    g = build_ontology_nx_graph()
    nx.write_graphml(g, path)


def write_true_dag_viz(adj: np.ndarray, path: Path) -> None:
    import causal_prepare as cp
    cp.visualize_dag(adj, VARIABLES, title="True causal DAG (synthetic)",
                     save_path=str(path))


def main():
    out = HERE
    data = sample_data(n=2000, seed=42)
    write_csv(data, out / "synthetic_causal.csv")
    adj = build_true_adj(VARIABLES, TRUE_EDGES)
    np.save(out / "true_dag.npy", adj)
    write_ttl(out / "synthetic_ontology.ttl")
    write_graphml(out / "synthetic_graph.graphml")
    write_true_dag_viz(adj, out / "true_dag.png")
    print(f"Wrote: synthetic_causal.csv (shape {data.shape})")
    print(f"Wrote: true_dag.npy (shape {adj.shape})")
    print(f"Wrote: true_dag.png")
    print(f"Wrote: synthetic_ontology.ttl ({len(TTL)} chars)")
    print(f"Wrote: synthetic_graph.graphml")


if __name__ == "__main__":
    main()
