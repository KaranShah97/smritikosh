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


def test_should_resolve_a_call_to_an_enum_method() -> None:
    edges = _edges(
        {
            "app/Mti.kt": """
            package app

            enum class Mti(val code: String) {
                AUTH("0100"),
                ADVICE("0120");

                fun isAuth(): Boolean = this == AUTH
            }
            """,
            "app/Log.kt": """
            package app

            class Log(val mti: Mti) {
                fun check() = this.mti.isAuth()
            }
            """,
        }
    )

    assert edges == {("app/Log.kt:Log.check", "app/Mti.kt:Mti.isAuth")}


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


def test_should_resolve_imported_and_star_imported_top_level_functions() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Repo
            """,
            "utils/helpers.kt": """
            package utils

            fun helper() {}
            """,
            "ext/repos.kt": """
            package ext

            import app.Repo

            fun Repo.save() {}
            """,
            "svc/Service.kt": """
            package svc

            import app.Repo
            import utils.helper
            import ext.*

            fun run(repo: Repo) {
                helper()
                repo.save()
            }
            """,
        }
    )

    assert edges == {
        ("svc/Service.kt:run", "utils/helpers.kt:helper"),
        ("svc/Service.kt:run", "ext/repos.kt:save"),
    }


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


def test_should_follow_a_superclass_and_super_calls() -> None:
    edges = _edges(
        {
            "app/Base.kt": """
            package app

            open class Base {
                open fun save() {}
                fun load() {}
            }
            """,
            "app/Sub.kt": """
            package app

            class Sub : Base(), java.io.Serializable {
                override fun save() {
                    super.save()
                    load()
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Sub.kt:Sub.save", "app/Base.kt:Base.save"),
        ("app/Sub.kt:Sub.save", "app/Base.kt:Base.load"),
    }


def test_should_resolve_nullable_this_and_asserted_receivers() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Repo {
                fun save() {}
                fun load() {}
                fun drop() {}
            }
            """,
            "app/Service.kt": """
            package app

            class Service @Inject constructor(private val repo: Repo) {
                private var cache: Repo? = null
                fun run() {
                    cache?.save()
                    this.repo.load()
                    cache!!.drop()
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.kt:Service.run", "app/Repo.kt:Repo.save"),
        ("app/Service.kt:Service.run", "app/Repo.kt:Repo.load"),
        ("app/Service.kt:Service.run", "app/Repo.kt:Repo.drop"),
    }


def test_should_type_an_untyped_val_from_its_constructor() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Repo { fun save() {} }
            """,
            "app/Service.kt": """
            package app

            class Service {
                fun run() {
                    val repo = Repo()
                    repo.save()
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.kt:Service.run", "app/Repo.kt:Repo"),
        ("app/Service.kt:Service.run", "app/Repo.kt:Repo.save"),
    }


def test_should_resolve_a_companion_object_call() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Repo {
                companion object {
                    fun create() {}
                }
            }
            """,
            "app/Service.kt": """
            package app

            fun run() {
                Repo.create()
            }
            """,
        }
    )

    assert edges == {("app/Service.kt:run", "app/Repo.kt:Repo.create")}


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
