"""The tile grid's rules, without Qt."""

from rigconf import store
from rigconf.tiles import Grid


def test_new_profiles_fill_empty_slots_then_add_rows():
    g = Grid(1, 2)
    assert g.place(["b", "a", "c"], order=["c"])
    assert g.tiles == {"c": (0, 0), "a": (0, 1), "b": (1, 0)}
    assert g.rows == 2
    assert not g.place(["a", "b", "c"])  # nothing to do


def test_bad_positions_are_replaced_and_gone_profiles_dropped():
    g = Grid.from_state({"rows": 2, "cols": 2, "tiles": {"a": [5, 5], "b": [0, 0], "c": [0, 0], "x": [1, 1]}})
    g.place(["a", "b", "c"])
    assert g.tiles["b"] == (0, 0)  # first by name keeps the slot
    assert set(g.tiles) == {"a", "b", "c"} and len(set(g.tiles.values())) == 3
    assert all(0 <= r < 2 and 0 <= c < 2 for r, c in g.tiles.values())


def test_move_swaps_and_rows_columns_insert_and_remove():
    g = Grid(2, 2, {"a": (0, 0), "b": (0, 1)})
    g.move("a", 0, 1)
    assert g.tiles == {"a": (0, 1), "b": (0, 0)}
    g.move("a", 1, 1)
    assert g.tiles == {"a": (1, 1), "b": (0, 0)}
    g.insert_row(0)
    g.insert_col(1)
    assert (g.rows, g.cols) == (3, 3) and g.tiles == {"a": (2, 2), "b": (1, 0)}
    assert not g.remove_row(2)  # not empty
    assert g.remove_row(0) and g.remove_col(1)
    assert (g.rows, g.cols) == (2, 2) and g.tiles == {"a": (1, 1), "b": (0, 0)}


def test_layout_round_trips_through_gui_toml(tmp_path, monkeypatch):
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    g = Grid(2, 3, {"hex beam.1": (1, 2), "dipole": (0, 0)})
    store.save_gui({"last_rig": "ft-dx10", "defaults": {"tile": 96, "rows": 3, "cols": 4},
                    "grid": {"ft-dx10": g.state()}, "order": {"ft-dx10": ["x"], "ft-891": ["y", "z"]}})
    state = store.load_gui()
    assert Grid.from_state(state["grid"]["ft-dx10"]).tiles == g.tiles
    assert state["defaults"]["tile"] == 96
    assert state["order"] == {"ft-891": ["y", "z"]}  # kept until that rig gets a grid
