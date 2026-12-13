from tests.indexing._graph_helpers import graph_edges as _edges
from tests.indexing._graph_helpers import graph_one as _graph


def test_should_treat_an_object_as_a_class() -> None:
    symbols, _, _ = _graph(
        "Config.kt",
        """
        package app

        object Config { fun load() {} }
        """,
    )

    config = [(s.id, s.kind) for s in symbols if s.name == "Config"]
    assert config == [("Config.kt:Config", "class")]


def test_should_emit_one_symbol_for_an_enum() -> None:
    symbols, _, _ = _graph(
        "Color.kt",
        """
        package app

        enum class Color { RED, GREEN }
        """,
    )

    color = [(s.id, s.kind) for s in symbols if s.name == "Color"]
    assert color == [("Color.kt:Color", "class")]


def test_should_resolve_a_top_level_function_in_the_same_package() -> None:
    edges = _edges(
        {
            "util.kt": """
            package app

            fun helper() {}
            """,
            "service.kt": """
            package app

            fun run() {
                helper()
            }
            """,
        }
    )

    assert edges == {("service.kt:run", "util.kt:helper")}


def test_should_resolve_a_member_call_via_implicit_this() -> None:
    edges = _edges(
        {
            "Cache.kt": """
            package app

            class Cache {
                fun refresh() {
                    update()
                }
                fun update() {}
            }
            """
        }
    )

    assert edges == {("Cache.kt:Cache.refresh", "Cache.kt:Cache.update")}


def test_should_resolve_a_call_on_a_typed_constructor_property() -> None:
    edges = _edges(
        {
            "lib/Repo.kt": """
            package lib

            class Repo { fun save() {} }
            """,
            "app/Service.kt": """
            package app

            import lib.Repo

            class Service(private val repo: Repo) {
                fun run() {
                    repo.save()
                }
            }
            """,
        }
    )

    assert edges == {("app/Service.kt:Service.run", "lib/Repo.kt:Repo.save")}


def test_should_resolve_a_constructor_call() -> None:
    edges = _edges(
        {
            "lib/Repo.kt": """
            package lib

            class Repo { fun save() {} }
            """,
            "app/Service.kt": """
            package app

            import lib.Repo

            class Service {
                fun run() {
                    Repo().save()
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.kt:Service.run", "lib/Repo.kt:Repo"),
        ("app/Service.kt:Service.run", "lib/Repo.kt:Repo.save"),
    }


def test_should_resolve_an_object_member_call() -> None:
    edges = _edges(
        {
            "app/Config.kt": """
            package app

            object Config { fun load() {} }
            """,
            "app/Service.kt": """
            package app

            fun run() {
                Config.load()
            }
            """,
        }
    )

    assert edges == {("app/Service.kt:run", "app/Config.kt:Config.load")}


def test_should_resolve_an_extension_function_call() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Repo
            """,
            "app/ext.kt": """
            package app

            fun Repo.save() {}

            fun run() {
                val repo: Repo = make()
                repo.save()
            }
            """,
        }
    )

    assert ("app/ext.kt:run", "app/ext.kt:save") in edges


def test_should_resolve_a_kotlin_call_into_a_java_class() -> None:
    edges = _edges(
        {
            "lib/Repo.java": """
            package lib;

            class Repo { void save() {} }
            """,
            "app/Service.kt": """
            package app

            import lib.Repo

            class Service(private val repo: Repo) {
                fun run() {
                    repo.save()
                }
            }
            """,
        }
    )

    assert edges == {("app/Service.kt:Service.run", "lib/Repo.java:Repo.save")}


def test_should_not_guess_an_ambiguous_top_level_function() -> None:
    edges = _edges(
        {
            "a.kt": """
            package app

            fun helper() {}
            """,
            "b.kt": """
            package app

            fun helper() {}
            """,
            "c.kt": """
            package app

            fun run() {
                helper()
            }
            """,
        }
    )

    assert edges == set()


def test_should_not_resolve_a_receiver_of_an_unknown_type() -> None:
    edges = _edges(
        {
            "app/Service.kt": """
            package app

            class Service {
                fun run(client: Client) {
                    client.send()
                }
            }
            """
        }
    )

    assert edges == set()
