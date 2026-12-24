from tests.indexing._graph_helpers import graph_edges as _edges
from tests.indexing._graph_helpers import graph_one as _graph
from tests.indexing._graph_helpers import graph_sites as _sites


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


def test_should_mark_functions_without_a_body_as_abstract() -> None:
    symbols, _, _ = _graph(
        "Repo.kt",
        """
        interface Repo {
            fun save()
            fun flush() {}
            fun size(): Int = 0
        }

        class SqlRepo(val size: Int)
        """,
    )

    assert {s.id for s in symbols if "abstract" in s.facts.get("traits", [])} == {
        "Repo.kt:Repo.save"
    }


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


def test_should_pick_the_extension_function_for_the_receiver_type() -> None:
    edges = _edges(
        {
            "app/ext.kt": """
            package app

            class Card
            class Bank

            fun Card.request(id: Int) {}
            fun Bank.request(id: Int) {}

            fun run(bank: Bank) {
                bank.request(1)
            }
            """,
        }
    )

    assert edges == {("app/ext.kt:run", "app/ext.kt:request@8")}


def test_should_type_a_local_by_the_left_side_of_an_elvis() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Card {
                fun close() {}
            }

            class Repo {
                fun find(): Card? = null
            }

            fun run(repo: Repo) {
                val card = repo.find() ?: throw IllegalStateException()
                card.close()
            }
            """,
        }
    )

    assert ("app/Repo.kt:run", "app/Repo.kt:Card.close") in edges


def test_should_type_a_cast_by_its_target() -> None:
    edges = _edges(
        {
            "app/Card.kt": """
            package app

            class Card {
                fun close() {}
                fun open() {}
            }

            fun run(x: Any) {
                val card = x as? Card
                card?.close()
                val opened = (x as Card).open()
            }
            """,
        }
    )

    assert edges == {
        ("app/Card.kt:run", "app/Card.kt:Card.close"),
        ("app/Card.kt:run", "app/Card.kt:Card.open"),
    }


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


def test_should_pick_an_overload_by_argument_count_and_defaults() -> None:
    edges = _edges(
        {
            "app/utils.kt": """
            package app

            fun load(): String = ""
            fun load(path: String, strict: Boolean = false): String = path
            """,
            "app/Test.kt": """
            package app

            fun run() {
                load()
                load("a.json")
            }
            """,
        }
    )

    assert edges == {
        ("app/Test.kt:run", "app/utils.kt:load"),
        ("app/Test.kt:run", "app/utils.kt:load@5"),
    }


def test_should_type_calls_on_returned_values() -> None:
    edges = _edges(
        {
            "app/Strategy.kt": """
            package app

            interface Strategy {
                fun run()
            }

            class Repo { fun save() {} }
            """,
            "app/Factory.kt": """
            package app

            class Factory {
                fun strategy(type: String): Strategy? = null
                fun repo() = Repo()
            }
            """,
            "app/Service.kt": """
            package app

            class Service(private val factory: Factory) {
                fun go() {
                    factory.strategy("a")!!.run()
                    val repo = factory.repo()
                    repo.save()
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Factory.kt:Factory.repo", "app/Strategy.kt:Repo"),
        ("app/Service.kt:Service.go", "app/Factory.kt:Factory.strategy"),
        ("app/Service.kt:Service.go", "app/Factory.kt:Factory.repo"),
        ("app/Service.kt:Service.go", "app/Strategy.kt:Strategy.run"),
        ("app/Service.kt:Service.go", "app/Strategy.kt:Repo.save"),
    }


def test_should_type_a_local_that_shadows_a_field_through_copy() -> None:
    edges = _edges(
        {
            "app/Wrapper.kt": """
            package app

            data class Wrapper(val id: String) { fun build() {} }
            """,
            "app/Request.kt": """
            package app

            class Request(private val wrapper: Wrapper) {
                fun copy() {
                    val wrapper = wrapper.copy(id = "x")
                    wrapper.build()
                }
            }
            """,
        }
    )

    assert edges == {("app/Request.kt:Request.copy", "app/Wrapper.kt:Wrapper.build")}


def test_should_type_a_field_inherited_from_another_file() -> None:
    edges = _edges(
        {
            "app/Ledger.kt": """
            package app

            class LedgerService { fun debit() {} }
            """,
            "app/BaseTest.kt": """
            package app

            abstract class BaseTest { lateinit var ledgerService: LedgerService }
            """,
            "app/DebitTest.kt": """
            package app

            class DebitTest : BaseTest() {
                fun test() { ledgerService.debit() }
            }
            """,
        }
    )

    assert edges == {
        ("app/DebitTest.kt:DebitTest.test", "app/Ledger.kt:LedgerService.debit")
    }


def test_should_resolve_this_in_an_extension_function() -> None:
    edges = _edges(
        {
            "app/Validation.kt": """
            package app

            interface Validation {
                fun skip(): Boolean
                fun validate()
            }

            fun Validation.apply() {
                if (!skip()) this.validate()
            }
            """,
            "app/Request.kt": """
            package app

            class Request {
                fun amount() = this.visaAmount()
            }

            fun Request.visaAmount(): Int = 0
            """,
        }
    )

    assert edges == {
        ("app/Validation.kt:apply", "app/Validation.kt:Validation.skip"),
        ("app/Validation.kt:apply", "app/Validation.kt:Validation.validate"),
        ("app/Request.kt:Request.amount", "app/Request.kt:visaAmount"),
    }


def test_should_resolve_a_nested_class_constructor() -> None:
    edges = _edges(
        {
            "app/Config.kt": """
            package app

            class Config {
                class Writer { fun write() {} }
            }
            """,
            "app/Test.kt": """
            package app

            fun run() {
                val writer = Config.Writer()
                writer.write()
            }
            """,
        }
    )

    assert edges == {
        ("app/Test.kt:run", "app/Config.kt:Config.Writer"),
        ("app/Test.kt:run", "app/Config.kt:Config.Writer.write"),
    }


def test_should_keep_the_receiver_type_through_apply_and_also() -> None:
    edges = _edges(
        {
            "app/AccountFactory.kt": """
            package app

            class AccountFactory {
                var tenant = ""
                fun withTenant(id: String) = apply { tenant = id }
                fun build() {}
            }

            fun viaApply() = AccountFactory().withTenant("t").build()
            fun viaAlso() = AccountFactory().also { println(it) }.build()
            """,
        }
    )

    factory = "app/AccountFactory.kt:AccountFactory"
    assert edges == {
        ("app/AccountFactory.kt:viaApply", factory),
        ("app/AccountFactory.kt:viaApply", f"{factory}.withTenant"),
        ("app/AccountFactory.kt:viaApply", f"{factory}.build"),
        ("app/AccountFactory.kt:viaAlso", factory),
        ("app/AccountFactory.kt:viaAlso", f"{factory}.build"),
    }


def test_should_type_a_top_level_property_in_its_file() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Repo { fun save() {} }

            val declaredRepo: Repo = Repo()
            val inferredRepo = Repo()

            fun saveDeclared() = declaredRepo.save()
            fun saveInferred() = inferredRepo.save()
            """,
        }
    )

    assert edges == {
        ("app/Repo.kt:saveDeclared", "app/Repo.kt:Repo.save"),
        ("app/Repo.kt:saveInferred", "app/Repo.kt:Repo.save"),
    }


def test_should_resolve_an_extension_function_declared_in_a_class() -> None:
    edges = _edges(
        {
            "app/Service.kt": """
            package app

            class Log { fun merchant(): Log = this }

            class Service {
                fun handle(log: Log) = log.merchant().withPos()
                private fun Log.withPos(): Log = this
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.kt:Service.handle", "app/Service.kt:Log.merchant"),
        ("app/Service.kt:Service.handle", "app/Service.kt:Service.withPos"),
    }


def test_should_resolve_function_references() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Repo {
                fun save(s: String) {}
                fun log() {}
                fun log(s: String) {}
                class Inner {
                    fun go(s: String) {}
                }
            }

            fun top(s: String) {}
            """,
            "app/Service.kt": """
            package app

            class Service(private val repo: Repo) {
                fun handle(s: String) {}

                fun run(items: List<String>) {
                    items.forEach(repo::save)
                    items.forEach(this::handle)
                    items.forEach(::top)
                    items.forEach(repo::log)
                    val make = ::Repo
                    val go = Repo.Inner::go
                }
            }
            """,
        }
    )

    run = "app/Service.kt:Service.run"
    assert edges == {
        (run, "app/Repo.kt:Repo.save"),
        (run, "app/Service.kt:Service.handle"),
        (run, "app/Repo.kt:top"),
        (run, "app/Repo.kt:Repo"),
        (run, "app/Repo.kt:Repo.Inner.go"),
    }


def test_should_type_elements_of_generic_containers() -> None:
    edges = _edges(
        {
            "app/Service.kt": """
            package app

            import java.util.Optional

            class Card {
                fun activate() {}
            }

            interface CardRepo {
                fun findById(id: String): Optional<Card>
                fun findAll(): List<Card>
            }

            class Service(
                private val repo: CardRepo,
                private val cards: MutableList<Card>,
            ) {
                fun byId() = repo.findById("1").get().activate()
                fun filtered() = repo.findAll().filter { true }.first().activate()
                fun field() = cards.firstOrNull()?.activate()
                fun param(byId: Map<String, Card?>) = byId.getValue("x")?.activate()
                fun mapped() = repo.findAll().map { it }.first().activate()
            }
            """,
        }
    )

    service, card = "app/Service.kt:Service", "app/Service.kt:Card.activate"
    assert edges == {
        (f"{service}.byId", "app/Service.kt:CardRepo.findById"),
        (f"{service}.byId", card),
        (f"{service}.filtered", "app/Service.kt:CardRepo.findAll"),
        (f"{service}.filtered", card),
        (f"{service}.field", card),
        (f"{service}.param", card),
        (f"{service}.mapped", "app/Service.kt:CardRepo.findAll"),
    }


def test_should_not_resolve_this_or_super_in_an_anonymous_object_to_the_class() -> None:
    edges = _edges(
        {
            "app/Reader.kt": """
            package app

            import java.io.FilterReader
            import java.io.StringReader

            open class Base {
                open fun close() {}
            }

            class Reader : Base() {
                fun read() {
                    val input = object : FilterReader(StringReader("")) {
                        override fun close() {
                            super.close()
                            this.close()
                            done()
                        }
                        fun done() {}
                    }
                    this.close()
                }
            }
            """,
        }
    )

    # The object's methods keep their ids but are not members of Reader.
    assert edges == {
        ("app/Reader.kt:Reader.read", "app/Reader.kt:Base.close"),
        ("app/Reader.kt:Reader.close", "app/Reader.kt:Reader.done"),
    }


def test_should_resolve_fully_qualified_names() -> None:
    edges = _edges(
        {
            "app/dtos/Visa.kt": """
            package app.dtos

            class Visa(val id: String) {
                fun send() {}
            }
            """,
            "app/Service.kt": """
            package app

            fun run() {
                app.dtos.Visa("1").send()
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.kt:run", "app/dtos/Visa.kt:Visa.Visa"),
        ("app/Service.kt:run", "app/dtos/Visa.kt:Visa.send"),
    }


def test_should_type_lambda_parameters() -> None:
    edges = _edges(
        {
            "app/Service.kt": """
            package app

            class Item {
                fun ship() {}
            }

            class Card {
                fun activate() {}
                fun items(): List<Item> = listOf()
            }

            class Service(
                private val cards: List<Card>,
                private val byId: Map<String, Card>,
            ) {
                fun each() = cards.forEach { it.activate() }
                fun named() = cards.forEach { card -> card.activate() }
                fun nested() = cards.forEach { it.items().forEach { it.ship() } }
                fun scoped(card: Card) = card.let { it.activate() }
                fun local() = cards.forEach {
                    val c = it
                    c.activate()
                }
                fun entries() = byId.forEach { it.activate() }
                fun pairs() = byId.forEach { (k, card) -> card.activate() }
            }
            """,
        }
    )

    service, card = "app/Service.kt:Service", "app/Service.kt:Card"
    assert edges == {
        (f"{service}.each", f"{card}.activate"),
        (f"{service}.named", f"{card}.activate"),
        (f"{service}.nested", f"{card}.items"),
        (f"{service}.nested", "app/Service.kt:Item.ship"),
        (f"{service}.scoped", f"{card}.activate"),
        (f"{service}.local", f"{card}.activate"),
    }


def test_should_link_an_interface_call_to_its_implementation_as_possible() -> None:
    files = {
        "app/Repo.kt": """
        package app

        interface Repo {
            fun save(force: Boolean = false)
        }

        class SqlRepo : Repo {
            override fun save(force: Boolean) {}
        }
        """,
        "app/Service.kt": """
        package app

        class Service(private val repo: Repo) {
            fun run() {
                repo.save()
            }
        }
        """,
    }

    assert _edges(files) == {("app/Service.kt:Service.run", "app/Repo.kt:Repo.save")}
    assert _edges(files, possible=True) == {
        ("app/Service.kt:Service.run", "app/Repo.kt:SqlRepo.save")
    }


def test_should_type_a_mock_by_its_type_argument() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Repo {
                fun save() {}
            }
            """,
            "app/RepoTest.kt": """
            package app

            class RepoTest {
                private val repo = mockk<Repo>()

                fun saves() {
                    every { repo.save() } returns Unit
                    verify(exactly = 1) { repo.save() }
                }
            }
            """,
        }
    )

    assert edges == {("app/RepoTest.kt:RepoTest.saves", "app/Repo.kt:Repo.save")}


def test_should_see_through_verify_and_spyk_to_the_mock() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Repo {
                fun save() {}
                fun drop() {}
            }
            """,
            "app/RepoTest.kt": """
            package app

            class RepoTest {
                private val repo = spyk(Repo())

                fun saves() {
                    repo.save()
                    verify(repo, times(1)).drop()
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/RepoTest.kt:RepoTest", "app/Repo.kt:Repo"),
        ("app/RepoTest.kt:RepoTest.saves", "app/Repo.kt:Repo.save"),
        ("app/RepoTest.kt:RepoTest.saves", "app/Repo.kt:Repo.drop"),
    }


def test_should_prefer_the_class_in_the_callers_module_when_modules_share_a_name():
    utils = "src/test/kotlin/app/test/TestUtils.kt"
    edges = _edges(
        {
            f"a/{utils}": """
            package app.test

            object TestUtils { fun load() {} }
            """,
            f"b/{utils}": """
            package app.test

            object TestUtils { fun parse() {} }
            """,
            "a/src/test/kotlin/app/ATest.kt": """
            package app

            import app.test.TestUtils

            class ATest { fun run() { TestUtils.load() } }
            """,
            "b/src/test/kotlin/app/BTest.kt": """
            package app

            import app.test.TestUtils

            class BTest { fun run() { TestUtils.parse() } }
            """,
        }
    )

    assert edges == {
        ("a/src/test/kotlin/app/ATest.kt:ATest.run", f"a/{utils}:TestUtils.load"),
        ("b/src/test/kotlin/app/BTest.kt:BTest.run", f"b/{utils}:TestUtils.parse"),
    }


def test_should_prefer_a_src_class_over_a_copy_in_build_output() -> None:
    edges = _edges(
        {
            "commons/bin/main/app/Event.kt": """
            package app

            class Event { fun send() {} }
            """,
            "commons/src/main/kotlin/app/Event.kt": """
            package app

            class Event { fun send() {} }
            """,
            "src/main/kotlin/app/Publisher.kt": """
            package app

            class Publisher { fun run() { Event().send() } }
            """,
        }
    )

    assert edges == {
        (
            "src/main/kotlin/app/Publisher.kt:Publisher.run",
            "commons/src/main/kotlin/app/Event.kt:Event",
        ),
        (
            "src/main/kotlin/app/Publisher.kt:Publisher.run",
            "commons/src/main/kotlin/app/Event.kt:Event.send",
        ),
    }


def test_should_report_a_call_site_by_its_callee_on_one_line() -> None:
    sites = _sites(
        {
            "app/Service.kt": """
            package app

            class Repo { fun save() {} }

            class Service(private val repo: Repo) {
                fun run() {
                    repo
                        .save()
                    repo.let { it }
                }
            }
            """,
        }
    )

    assert [(s.name, s.line, s.column, s.status) for s in sites] == [
        ("repo.save", 9, 14, "resolved_internal"),
    ]


def test_should_resolve_an_imported_nested_class() -> None:
    edges = _edges(
        {
            "app/contract/Contract.kt": """
            package app.contract

            object Contract {
                class Screen { fun show() {} }
            }
            """,
            "app/ui/View.kt": """
            package app.ui

            import app.contract.Contract.Screen

            fun run(screen: Screen) { screen.show() }
            """,
        }
    )

    assert edges == {
        ("app/ui/View.kt:run", "app/contract/Contract.kt:Contract.Screen.show")
    }


def test_should_type_an_object_literal_by_its_one_supertype() -> None:
    edges = _edges(
        {
            "app/Listener.kt": """
            package app

            interface Listener { fun done() }

            fun run() {
                val listener = object : Listener {
                    override fun done() {}
                }
                listener.done()
            }
            """,
        }
    )

    assert edges == {("app/Listener.kt:run", "app/Listener.kt:Listener.done")}


def test_should_read_an_import_followed_by_a_comment() -> None:
    _, _, imports = _graph(
        "app/Service.kt",
        """
        package app

        import app.repo.Repo // the main one
        import app.repo.save

        /** Saves things. */
        fun run() {}
        """,
    )

    assert [(i.module, i.name) for i in imports] == [
        ("app", None),
        ("app.repo", "Repo"),
        ("app.repo", "save"),
    ]


def test_should_type_an_enum_constant_by_its_enum() -> None:
    edges = _edges(
        {
            "app/Status.kt": """
            package app

            enum class Status { ACTIVE, RETIRED }

            fun Status.label(): String = name
            """,
            "app/ui/View.kt": """
            package app.ui

            import app.Status
            import app.label

            fun run() { Status.RETIRED.label() }
            """,
        }
    )

    assert edges == {("app/ui/View.kt:run", "app/Status.kt:label")}


def test_should_keep_the_declared_type_of_an_upper_case_property() -> None:
    edges = _edges(
        {
            "app/Parsers.kt": """
            package app

            class Parser { fun parse() {} }

            object Parsers {
                val DATE: Parser = Parser()
            }

            fun run() { Parsers.DATE.parse() }
            """,
        }
    )

    assert ("app/Parsers.kt:run", "app/Parsers.kt:Parser.parse") in edges


def test_should_prefer_a_top_level_function_in_the_same_module() -> None:
    helper = """
    package app.testutils

    fun randomId() = "1"
    """
    edges = _edges(
        {
            "gateway/src/test/kotlin/app/testutils/Helpers.kt": helper,
            "service/src/test/kotlin/app/testutils/Helpers.kt": helper,
            "gateway/src/test/kotlin/app/HandlerTest.kt": """
            package app

            import app.testutils.randomId

            fun check() { randomId() }
            """,
        }
    )

    assert edges == {
        (
            "gateway/src/test/kotlin/app/HandlerTest.kt:check",
            "gateway/src/test/kotlin/app/testutils/Helpers.kt:randomId",
        )
    }


def test_should_keep_tied_member_overloads_over_a_top_level_function() -> None:
    files = {
        "app/Processor.kt": """
        package app

        class Credit
        class Debit

        class Processor {
            fun process(txn: Credit) {}
            fun process(txn: Debit) {}
        }

        fun process(count: Int) {}

        fun run(processor: Processor, credit: Credit) { processor.process(credit) }
        """,
    }

    assert _edges(files) == set()
    assert _edges(files, possible=True) == {
        ("app/Processor.kt:run", "app/Processor.kt:Processor.process"),
        ("app/Processor.kt:run", "app/Processor.kt:Processor.process@9"),
    }


def test_should_not_call_a_plain_top_level_function_on_a_receiver() -> None:
    edges = _edges(
        {
            "app/Repo.kt": """
            package app

            class Repo
            class Stream : java.io.Closeable
            class Other

            fun save() {}
            fun Other.load() {}
            fun List<String>.dump() {}
            fun Closeable.shut() {}
            fun Any.log() {}

            fun run(repo: Repo, stream: Stream) {
                repo.save()
                repo.load()
                repo.dump()
                repo.log()
                stream.shut()
            }
            """,
        }
    )

    assert edges == {
        ("app/Repo.kt:run", "app/Repo.kt:log"),
        ("app/Repo.kt:run", "app/Repo.kt:shut"),
    }


def test_should_resolve_an_import_by_its_alias() -> None:
    edges = _edges(
        {
            "app/data/Repo.kt": """
            package app.data

            class Repo { fun save() {} }

            fun store() {}
            """,
            "app/ui/View.kt": """
            package app.ui

            import app.data.Repo as Storage
            import app.data.store as keep

            fun run(storage: Storage) {
                storage.save()
                keep()
            }
            """,
        }
    )

    assert edges == {
        ("app/ui/View.kt:run", "app/data/Repo.kt:Repo.save"),
        ("app/ui/View.kt:run", "app/data/Repo.kt:store"),
    }


def test_should_pick_among_extensions_imported_by_one_name() -> None:
    edges = _edges(
        {
            "app/theme/Theme.kt": """
            package app.theme

            class Theme

            fun Theme.model() {}
            """,
            "app/footer/Footer.kt": """
            package app.footer

            class Footer

            fun Footer.model() {}
            """,
            "app/ui/View.kt": """
            package app.ui

            import app.footer.Footer
            import app.footer.model
            import app.theme.Theme
            import app.theme.model

            fun run(theme: Theme, footer: Footer) {
                theme.model()
                footer.model()
            }
            """,
        }
    )

    assert edges == {
        ("app/ui/View.kt:run", "app/theme/Theme.kt:model"),
        ("app/ui/View.kt:run", "app/footer/Footer.kt:model"),
    }


def test_should_resolve_an_extension_on_a_nested_class() -> None:
    edges = _edges(
        {
            "app/Result.kt": """
            package app

            class Result {
                enum class Status { OK, FAILED }
            }
            """,
            "app/ui/View.kt": """
            package app.ui

            import app.Result

            fun Result.Status.label() = name

            fun show(status: Result.Status) { status.label() }
            """,
        }
    )

    assert edges == {("app/ui/View.kt:show", "app/ui/View.kt:label")}


def test_should_find_a_same_package_extension_past_unrelated_imports() -> None:
    edges = _edges(
        {
            "app/footer/Footer.kt": """
            package app.footer

            class Footer : java.io.Serializable

            fun Footer.model() {}
            fun List<Footer>.model() {}
            """,
            "app/section/Section.kt": """
            package app.section

            class Section : java.io.Serializable

            fun Section.model() {}
            """,
            "app/section/View.kt": """
            package app.section

            import app.footer.model

            fun run(section: Section) { section.model() }
            """,
        }
    )

    assert edges == {("app/section/View.kt:run", "app/section/Section.kt:model")}


def test_should_keep_an_imported_library_function_over_the_package() -> None:
    edges = _edges(
        {
            "app/Helpers.kt": """
            package app

            fun assertEquals(expected: String, actual: String) {}
            """,
            "app/ViewTest.kt": """
            package app

            import org.junit.Assert.assertEquals

            fun check() { assertEquals("", "") }
            """,
        }
    )

    assert edges == set()


def test_should_resolve_an_extension_on_a_companion() -> None:
    edges = _edges(
        {
            "app/ApiError.kt": """
            package app

            class ApiError(val code: Int)
            """,
            "app/Fixtures.kt": """
            package app

            fun ApiError.Companion.sample() = ApiError(1)

            fun run() { ApiError.sample() }
            """,
        }
    )

    assert ("app/Fixtures.kt:run", "app/Fixtures.kt:sample") in edges


def test_should_pick_an_extension_by_receiver_before_preferring_the_module() -> None:
    edges = _edges(
        {
            "a/src/main/kotlin/app/Foo.kt": """
            package app

            class Foo
            fun Foo.toDto() {}
            """,
            "b/src/main/kotlin/app/Bar.kt": """
            package app

            class Bar
            fun Bar.toDto() {}
            """,
            "b/src/main/kotlin/app/Service.kt": """
            package app

            class Service(private val foo: Foo) {
                fun run() { foo.toDto() }
            }
            """,
        }
    )

    assert edges == {
        (
            "b/src/main/kotlin/app/Service.kt:Service.run",
            "a/src/main/kotlin/app/Foo.kt:toDto",
        )
    }


def test_should_keep_tied_member_overloads_over_an_extension() -> None:
    files = {
        "app/Processor.kt": """
        package app

        class Credit
        class Debit

        class Processor {
            fun process(txn: Credit) {}
            fun process(txn: Debit) {}
        }

        fun Processor.process(txn: Any) {}
        """,
        "app/Service.kt": """
        package app

        class Service(private val processor: Processor) {
            fun run(txn: Credit) {
                processor.process(txn)
            }
        }
        """,
    }

    assert _edges(files) == set()
    assert _edges(files, possible=True) == {
        ("app/Service.kt:Service.run", "app/Processor.kt:Processor.process"),
        ("app/Service.kt:Service.run", "app/Processor.kt:Processor.process@9"),
    }
