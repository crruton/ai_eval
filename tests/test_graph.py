from app.graph import KnowledgeGraph, Step, brandes


def chain():
    kg = KnowledgeGraph()
    kg.add_edge("A", "R", "B")
    kg.add_edge("B", "R", "C")
    kg.add_edge("C", "R", "D")
    kg.add_edge("A", "S", "X")
    return kg


def test_step_parse():
    s = Step.parse("~A|B*")
    assert s.rels == ("A", "B") and s.inverse and s.transitive


def test_forward_and_inverse_traversal():
    kg = chain()
    assert [p.end for p in kg.traverse("A", [Step.parse("R"), Step.parse("R")])] == ["C"]
    assert [p.end for p in kg.traverse("C", [Step.parse("~R")])] == ["B"]
    assert kg.traverse("A", [Step.parse("S"), Step.parse("R")]) == []
    assert kg.traverse("нет", [Step.parse("R")]) == []


def test_transitive_goes_to_root_and_keeps_path():
    kg = chain()
    (p,) = kg.traverse("D", [Step.parse("~R*")])
    assert p.nodes == ["D", "C", "B", "A"] and len(p.edges) == 3


def test_cycles_do_not_hang():
    kg = KnowledgeGraph()
    kg.add_edge("A", "R", "B")
    kg.add_edge("B", "R", "A")
    assert [p.nodes for p in kg.traverse("A", [Step.parse("R*")])] == [["A", "B"]]


def test_set_difference():
    kg = KnowledgeGraph()
    for t in ("T1", "T2", "T3"):
        kg.add_node(t, "Tariff")
    kg.add_edge("T2", "INCLUDES", "net")
    kg.add_edge("T3", "INCLUDES", "net")
    assert kg.set_difference("Tariff", "INCLUDES", "net") == (["T1"], ["T2", "T3"])


def test_distinct_objects_collapse_duplicates():
    kg = KnowledgeGraph()
    kg.add_edge("P", "HAS", "X", doc="d1")
    kg.add_edge("P", "HAS", "X", doc="d2")
    kg.add_edge("P", "HAS", "Y", doc="d3")
    assert kg.distinct_objects("P", "HAS") == ["X", "Y"]


def test_versions_sorted_by_date():
    kg = KnowledgeGraph()
    kg.add_edge("S", "LIM", "9", attrs={"d": "2024-08-15"})
    kg.add_edge("S", "LIM", "18", attrs={"d": "2022-05-01"})
    assert [e.o for e in kg.versions("S", "LIM", "d")] == ["18", "9"]


def test_betweenness_star_and_path():
    star = {"hub": {"a", "b", "c"}, "a": {"hub"}, "b": {"hub"}, "c": {"hub"}}
    assert brandes(star) == {"a": 0.0, "b": 0.0, "c": 0.0, "hub": 3.0}
    path = {"a": {"b"}, "b": {"a", "c"}, "c": {"b", "d"}, "d": {"c"}}
    assert brandes(path) == {"a": 0.0, "b": 2.0, "c": 2.0, "d": 0.0}
