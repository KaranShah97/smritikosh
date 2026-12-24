from tests.indexing._graph_helpers import graph_edges as _edges
from tests.indexing._graph_helpers import graph_one as _graph
from tests.indexing._graph_helpers import graph_sites as _sites


def test_should_name_methods_after_their_class() -> None:
    symbols, _, _ = _graph(
        "Repo.java",
        """
        package app;

        class Repo {
            Repo() {}
            void save() {}
        }
        """,
    )

    assert {(s.id, s.kind, s.parent) for s in symbols} == {
        ("Repo.java:Repo", "class", None),
        ("Repo.java:Repo.Repo", "method", "Repo.java:Repo"),
        ("Repo.java:Repo.save", "method", "Repo.java:Repo"),
    }


def test_should_read_the_package_past_an_annotation() -> None:
    _, _, imports = _graph(
        "app/package-info.java",
        """
        @Deprecated
        package com.app;
        """,
    )

    assert [(i.module, i.alias) for i in imports] == [("com.app", "package")]


def test_should_emit_one_symbol_for_an_enum() -> None:
    symbols, _, _ = _graph(
        "Color.java",
        """
        package app;

        enum Color { RED, GREEN }
        """,
    )

    color = [(s.id, s.kind) for s in symbols if s.name == "Color"]
    assert color == [("Color.java:Color", "class")]


def test_should_mark_methods_without_a_body_as_abstract() -> None:
    symbols, _, _ = _graph(
        "Repo.java",
        """
        interface Repo {
            void save();
            default void flush() {}
        }

        abstract class Base {
            abstract void load();
            Base() {}
        }
        """,
    )

    assert {s.id for s in symbols if "abstract" in s.facts.get("traits", [])} == {
        "Repo.java:Repo.save",
        "Repo.java:Base.load",
    }


def test_should_treat_an_interface_as_a_class() -> None:
    symbols, _, _ = _graph(
        "Store.java",
        """
        package app;

        interface Store { void save(); }
        """,
    )

    store = [(s.id, s.kind) for s in symbols if s.name == "Store"]
    assert store == [("Store.java:Store", "class")]


def test_should_resolve_self_calls_to_the_enclosing_class() -> None:
    edges = _edges(
        {
            "Cache.java": """
            package app;

            class Cache {
                void refresh() {
                    this.update();
                    update();
                }
                void update() {}
            }

            class Other {
                void update() {}
            }
            """
        }
    )

    assert edges == {("Cache.java:Cache.refresh", "Cache.java:Cache.update")}


def test_should_resolve_methods_called_on_a_new_instance() -> None:
    edges = _edges(
        {
            "lib/Repo.java": """
            package lib;

            class Repo {
                Repo() {}
                void save() {}
            }
            """,
            "app/Service.java": """
            package app;

            import lib.Repo;

            class Service {
                void run() {
                    new Repo().save();
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "lib/Repo.java:Repo.Repo"),
        ("app/Service.java:Service.run", "lib/Repo.java:Repo.save"),
    }


def test_should_resolve_a_call_on_a_typed_field() -> None:
    edges = _edges(
        {
            "lib/Repo.java": """
            package lib;

            class Repo { void save() {} }
            """,
            "app/Service.java": """
            package app;

            import lib.Repo;

            class Service {
                Repo repo;
                void run() {
                    repo.save();
                }
            }
            """,
        }
    )

    assert edges == {("app/Service.java:Service.run", "lib/Repo.java:Repo.save")}


def test_should_resolve_a_call_on_a_typed_parameter() -> None:
    edges = _edges(
        {
            "lib/Repo.java": """
            package lib;

            class Repo { void save() {} }
            """,
            "app/Service.java": """
            package app;

            import lib.Repo;

            class Service {
                void run(Repo repo) {
                    repo.save();
                }
            }
            """,
        }
    )

    assert edges == {("app/Service.java:Service.run", "lib/Repo.java:Repo.save")}


def test_should_resolve_a_call_on_a_typed_local() -> None:
    edges = _edges(
        {
            "lib/Repo.java": """
            package lib;

            class Repo {
                Repo() {}
                void save() {}
            }
            """,
            "app/Service.java": """
            package app;

            import lib.Repo;

            class Service {
                void run() {
                    Repo repo = new Repo();
                    repo.save();
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "lib/Repo.java:Repo.Repo"),
        ("app/Service.java:Service.run", "lib/Repo.java:Repo.save"),
    }


def test_should_resolve_the_same_parameter_name_in_different_methods() -> None:
    edges = _edges(
        {
            "lib/Repo.java": """
            package lib;

            class Repo { void save() {} }
            """,
            "lib/Cache.java": """
            package lib;

            class Cache { void save() {} }
            """,
            "app/Service.java": """
            package app;

            import lib.Repo;
            import lib.Cache;

            class Service {
                void run(Repo repo) {
                    repo.save();
                }
                void go(Cache repo) {
                    repo.save();
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "lib/Repo.java:Repo.save"),
        ("app/Service.java:Service.go", "lib/Cache.java:Cache.save"),
    }


def test_should_follow_inherited_methods_and_super() -> None:
    edges = _edges(
        {
            "app/Base.java": """
            package app;

            class Base {
                void save() {}
            }
            """,
            "app/Sub.java": """
            package app;

            class Sub extends Base {
                void run() {
                    save();
                    super.save();
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Sub.java:Sub.run", "app/Base.java:Base.save"),
    }


def test_should_follow_inheritance_past_an_external_ancestor() -> None:
    edges = _edges(
        {
            "app/Mid.java": """
            package app;

            class Mid extends HttpServlet { void save() {} }
            """,
            "app/Sub.java": """
            package app;

            class Sub extends Mid implements Serializable, Cloneable {
                void run() { save(); }
            }
            """,
        }
    )

    assert edges == {("app/Sub.java:Sub.run", "app/Mid.java:Mid.save")}


def test_should_not_look_past_an_external_parent() -> None:
    edges = _edges(
        {
            "app/Sub.java": """
            package app;

            class Sub extends HttpServlet {
                void run() { save(); }
            }
            """,
            "app/Other.java": """
            package app;

            class Other { void save() {} }
            """,
        }
    )

    assert edges == set()


def test_should_follow_interface_default_methods() -> None:
    edges = _edges(
        {
            "app/I.java": """
            package app;

            interface I { default void hello() {} }
            """,
            "app/J.java": """
            package app;

            interface J extends I {}
            """,
            "app/A.java": """
            package app;

            class A implements J, Runnable {
                void run() { hello(); }
            }
            """,
        }
    )

    assert edges == {("app/A.java:A.run", "app/I.java:I.hello")}


def test_should_read_generic_and_qualified_supertypes() -> None:
    edges = _edges(
        {
            "app/Base.java": """
            package app;

            class Base<T> { void save() {} }
            """,
            "lib/Sub.java": """
            package lib;

            class Sub extends app.Base<String> {
                void run() { save(); }
            }
            """,
        }
    )

    assert edges == {("lib/Sub.java:Sub.run", "app/Base.java:Base.save")}


def test_should_resolve_this_fields_generic_fields_and_loop_variables() -> None:
    edges = _edges(
        {
            "app/Repo.java": """
            package app;

            class Repo<T> { void save() {} void load() {} void drop() {} }
            """,
            "app/Service.java": """
            package app;

            import java.util.List;

            class Service {
                private final Repo<String> repo;
                void run(List<Repo> repos) {
                    this.repo.save();
                    repo.load();
                    for (Repo each : repos) {
                        each.drop();
                    }
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "app/Repo.java:Repo.save"),
        ("app/Service.java:Service.run", "app/Repo.java:Repo.load"),
        ("app/Service.java:Service.run", "app/Repo.java:Repo.drop"),
    }


def test_should_type_a_var_from_its_constructor() -> None:
    edges = _edges(
        {
            "app/Repo.java": """
            package app;

            class Repo<T> { void save() {} }
            """,
            "app/Service.java": """
            package app;

            class Service {
                void run() {
                    var repo = new Repo<String>();
                    repo.save();
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "app/Repo.java:Repo"),
        ("app/Service.java:Service.run", "app/Repo.java:Repo.save"),
    }


def test_should_resolve_an_outer_class_method_from_a_nested_class() -> None:
    edges = _edges(
        {
            "app/Outer.java": """
            package app;

            class Outer {
                void helper() {}
                class Inner {
                    void run() { helper(); }
                }
            }
            """
        }
    )

    assert edges == {("app/Outer.java:Outer.Inner.run", "app/Outer.java:Outer.helper")}


def test_should_not_guess_a_name_declared_with_two_types_in_one_method() -> None:
    edges = _edges(
        {
            "app/Repo.java": "package app;\n\nclass Repo { void save() {} }\n",
            "app/Cache.java": "package app;\n\nclass Cache { void save() {} }\n",
            "app/Service.java": """
            package app;

            class Service {
                void run() {
                    { Repo x = null; x.save(); }
                    { Cache x = null; x.save(); }
                }
            }
            """,
        }
    )

    assert edges == set()


def test_should_link_an_interface_call_to_its_implementations_as_possible() -> None:
    files = {
        "app/Repo.java": """
        package app;

        interface Repo { void save(); }
        """,
        "app/SqlRepo.java": """
        package app;

        class SqlRepo implements Repo {
            public void save() {}
        }
        """,
        "app/MemRepo.java": """
        package app;

        abstract class BaseRepo implements Repo {}

        class MemRepo extends BaseRepo {
            public void save() {}
            public void save(int times) {}
        }
        """,
        "app/Service.java": """
        package app;

        class Service {
            void run(Repo repo) {
                repo.save();
            }
        }
        """,
    }

    assert _edges(files) == {
        ("app/Service.java:Service.run", "app/Repo.java:Repo.save")
    }
    assert _edges(files, possible=True) == {
        ("app/Service.java:Service.run", "app/SqlRepo.java:SqlRepo.save"),
        ("app/Service.java:Service.run", "app/MemRepo.java:MemRepo.save"),
    }


def test_should_not_link_main_code_to_an_implementation_in_tests() -> None:
    files = {
        "src/main/java/app/Repo.java": """
        package app;

        interface Repo { void save(); }

        class SqlRepo implements Repo {
            public void save() {}
        }

        class Service {
            void run(Repo repo) { repo.save(); }
        }
        """,
        "src/test/java/app/FakeRepo.java": """
        package app;

        class FakeRepo implements Repo {
            public void save() {}
        }

        class RepoTest {
            void run(Repo repo) { repo.save(); }
        }
        """,
    }

    main, test = "src/main/java/app/Repo.java", "src/test/java/app/FakeRepo.java"
    assert _edges(files, possible=True) == {
        (f"{main}:Service.run", f"{main}:SqlRepo.save"),
        (f"{test}:RepoTest.run", f"{main}:SqlRepo.save"),
        (f"{test}:RepoTest.run", f"{test}:FakeRepo.save"),
    }


def test_should_resolve_a_static_import() -> None:
    edges = _edges(
        {
            "lib/Util.java": """
            package lib;

            class Util {
                static void help() {}
            }
            """,
            "app/Service.java": """
            package app;

            import static lib.Util.help;

            class Service {
                void run() {
                    help();
                }
            }
            """,
        }
    )

    assert edges == {("app/Service.java:Service.run", "lib/Util.java:Util.help")}


def test_should_resolve_a_type_in_the_same_package() -> None:
    edges = _edges(
        {
            "app/Repo.java": """
            package app;

            class Repo {
                Repo() {}
                void save() {}
            }
            """,
            "app/Service.java": """
            package app;

            class Service {
                void run() {
                    new Repo().save();
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "app/Repo.java:Repo.Repo"),
        ("app/Service.java:Service.run", "app/Repo.java:Repo.save"),
    }


def test_should_resolve_a_wildcard_import() -> None:
    edges = _edges(
        {
            "lib/Repo.java": """
            package lib;

            class Repo {
                Repo() {}
                void save() {}
            }
            """,
            "app/Service.java": """
            package app;

            import lib.*;

            class Service {
                void run() {
                    new Repo().save();
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "lib/Repo.java:Repo.Repo"),
        ("app/Service.java:Service.run", "lib/Repo.java:Repo.save"),
    }


def test_should_not_guess_the_target_of_an_unknown_receiver() -> None:
    edges = _edges(
        {
            "app/Service.java": """
            package app;

            class Service {
                void run(Object client) {
                    client.send();
                }
            }
            """
        }
    )

    assert edges == set()


def test_should_not_cross_languages() -> None:
    edges = _edges(
        {
            "run.py": """
            def save(): ...

            def run():
                save()
            """,
            "App.java": """
            package app;

            class App {
                void run() {
                    save();
                }
                void save() {}
            }
            """,
        }
    )

    assert edges == {
        ("run.py:run", "run.py:save"),
        ("App.java:App.run", "App.java:App.save"),
    }


def test_should_pick_an_overload_by_argument_count() -> None:
    edges = _edges(
        {
            "app/Repo.java": """
            package app;

            class Repo {
                void save(int a) {}
                void save(int a, int b) {}
                void log(String first, String... rest) {}
                void log() {}
            }
            """,
            "app/Service.java": """
            package app;

            class Service {
                void run(Repo repo) {
                    repo.save(1, 2);
                    repo.log("a", "b", "c");
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "app/Repo.java:Repo.save@6"),
        ("app/Service.java:Service.run", "app/Repo.java:Repo.log"),
    }


def test_should_link_overloads_tied_on_argument_count_as_possible() -> None:
    files = {
        "app/Repo.java": """
        package app;

        class Repo {
            Repo find(int id) { return this; }
            Repo find(String name) { return this; }
            void save() {}
        }
        """,
        "app/Service.java": """
        package app;

        class Service {
            void run(Repo repo, Object key) {
                repo.find(key).save();
            }
        }
        """,
    }

    assert _edges(files) == set()
    assert _edges(files, possible=True) == {
        ("app/Service.java:Service.run", "app/Repo.java:Repo.find"),
        ("app/Service.java:Service.run", "app/Repo.java:Repo.find@6"),
    }


def test_should_type_calls_on_returned_values() -> None:
    edges = _edges(
        {
            "app/Repo.java": """
            package app;

            class Repo { void save() {} }
            """,
            "app/Factory.java": """
            package app;

            class Factory { Repo make() { return new Repo(); } }
            """,
            "app/Service.java": """
            package app;

            class Service {
                private final Factory factory;
                void run() {
                    factory.make().save();
                    var repo = factory.make();
                    repo.save();
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Factory.java:Factory.make", "app/Repo.java:Repo"),
        ("app/Service.java:Service.run", "app/Factory.java:Factory.make"),
        ("app/Service.java:Service.run", "app/Repo.java:Repo.save"),
    }


def test_should_type_a_field_inherited_from_another_file() -> None:
    edges = _edges(
        {
            "app/Repo.java": """
            package app;

            class Repo { void save() {} }
            """,
            "app/BaseTest.java": """
            package app;

            abstract class BaseTest { protected Repo repo; }
            """,
            "app/ServiceTest.java": """
            package app;

            class ServiceTest extends BaseTest {
                void run() { repo.save(); }
            }
            """,
        }
    )

    assert edges == {
        ("app/ServiceTest.java:ServiceTest.run", "app/Repo.java:Repo.save")
    }


def test_should_resolve_method_references() -> None:
    edges = _edges(
        {
            "app/Repo.java": """
            package app;

            class Repo {
                void save(String s) {}
                static void audit(String s) {}
                void log() {}
                void log(String s) {}
            }
            """,
            "app/Service.java": """
            package app;

            import java.util.List;

            class Service {
                private Repo repo;

                void handle(String s) {}

                void run(List<String> items) {
                    items.forEach(repo::save);
                    items.forEach(this::handle);
                    items.forEach(Repo::audit);
                    items.forEach(repo::log);
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "app/Repo.java:Repo.save"),
        ("app/Service.java:Service.run", "app/Service.java:Service.handle"),
        ("app/Service.java:Service.run", "app/Repo.java:Repo.audit"),
    }


def test_should_type_elements_of_generic_containers() -> None:
    edges = _edges(
        {
            "app/Service.java": """
            package app;

            import java.util.List;
            import java.util.Optional;

            class Card {
                void activate() {}
            }

            class Repo {
                Optional<Card> findById(String id) { return Optional.empty(); }
                List<? extends Card> findAll() { return List.of(); }
            }

            class Service {
                private Repo repo;

                void byId() { repo.findById("1").orElseThrow().activate(); }
                void all() { repo.findAll().stream().findFirst().get().activate(); }
                void local() {
                    Optional<Card> card = repo.findById("1");
                    card.get().activate();
                }
            }
            """,
        }
    )

    service, card = "app/Service.java:Service", "app/Service.java:Card.activate"
    assert edges == {
        (f"{service}.byId", "app/Service.java:Repo.findById"),
        (f"{service}.byId", card),
        (f"{service}.all", "app/Service.java:Repo.findAll"),
        (f"{service}.all", card),
        (f"{service}.local", "app/Service.java:Repo.findById"),
        (f"{service}.local", card),
    }


def test_should_not_resolve_this_or_super_in_an_anonymous_class_to_the_class() -> None:
    edges = _edges(
        {
            "app/Reader.java": """
            package app;

            class Base {
                void close() {}
            }

            class Reader extends Base {
                void read() {
                    Runnable task = new Runnable() {
                        public void run() {
                            super.close();
                            this.close();
                            done();
                        }
                        void done() {}
                    };
                    this.close();
                }
            }
            """,
        }
    )

    # The object's methods keep their ids but are not members of Reader.
    assert edges == {
        ("app/Reader.java:Reader.read", "app/Reader.java:Base.close"),
        ("app/Reader.java:Reader.run", "app/Reader.java:Reader.done"),
    }


def test_should_resolve_fully_qualified_names() -> None:
    edges = _edges(
        {
            "app/dtos/Visa.java": """
            package app.dtos;

            public class Visa {
                public static Visa make() { return null; }
                public void send() {}
            }
            """,
            "app/Service.java": """
            package app;

            class Service {
                void run() { app.dtos.Visa.make().send(); }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "app/dtos/Visa.java:Visa.make"),
        ("app/Service.java:Service.run", "app/dtos/Visa.java:Visa.send"),
    }


def test_should_type_lambda_parameters() -> None:
    edges = _edges(
        {
            "app/Service.java": """
            package app;

            import java.util.List;
            import java.util.Optional;

            class Card {
                void activate() {}
            }

            class Service {
                private List<Card> cards;
                private Optional<Card> chosen;

                void each() { cards.forEach(card -> card.activate()); }
                void stream() { cards.stream().forEach(c -> c.activate()); }
                void optional() { chosen.ifPresent(c -> c.activate()); }
                void block() { cards.forEach(c -> { c.activate(); }); }
            }
            """,
        }
    )

    service, activate = "app/Service.java:Service", "app/Service.java:Card.activate"
    assert edges == {
        (f"{service}.each", activate),
        (f"{service}.stream", activate),
        (f"{service}.optional", activate),
        (f"{service}.block", activate),
    }


def test_should_see_through_mockito_to_the_mock() -> None:
    edges = _edges(
        {
            "app/Repo.java": """
            package app;

            class Repo {
                void save(int id) {}
                void drop(int id) {}
                void load(int id) {}
                void reset(int id) {}
            }
            """,
            "app/RepoTest.java": """
            package app;

            class RepoTest {
                private Repo repo;

                void saves() {
                    verify(repo, times(1)).save(1);
                    Mockito.verify(repo).drop(1);
                    doThrow(new RuntimeException()).when(repo).load(1);
                    server.verify(repo).reset(1);
                }
            }
            """,
        }
    )

    assert edges == {
        ("app/RepoTest.java:RepoTest.saves", "app/Repo.java:Repo.save"),
        ("app/RepoTest.java:RepoTest.saves", "app/Repo.java:Repo.drop"),
        ("app/RepoTest.java:RepoTest.saves", "app/Repo.java:Repo.load"),
    }


def test_should_type_a_cast_by_its_target() -> None:
    edges = _edges(
        {
            "app/Card.java": """
            package app;

            class Card {
                void close() {}
            }
            """,
            "app/Service.java": """
            package app;

            class Service {
                void run(Object x) {
                    ((Card) x).close();
                }
            }
            """,
        }
    )

    assert edges == {("app/Service.java:Service.run", "app/Card.java:Card.close")}


def test_should_report_each_call_site_except_library_calls() -> None:
    sites = _sites(
        {
            "app/Service.java": """
            package app;

            import org.slf4j.Logger;
            import static org.junit.Assert.assertTrue;

            class Repo {
                Repo find(int id) { return this; }
                Repo find(String name) { return this; }
                void save() {}
                void go() {}
                void info(String message) {}
            }

            interface Store { void put(); }

            class Mem implements Store { public void put() {} }

            class Service {
                Logger log;

                void run(Repo repo, Store store, Object key, Thing thing) {
                    repo.save();
                    repo.find(key);
                    store.put();
                    repo.find();
                    repo.toString();
                    log.info("x");
                    assertTrue(true);
                    thing.go();
                }
            }
            """,
        }
    )

    path = "app/Service.java"
    assert [(s.name, s.status, s.targets) for s in sites] == [
        ("repo.save", "resolved_internal", [f"{path}:Repo.save"]),
        ("repo.find", "possible", [f"{path}:Repo.find", f"{path}:Repo.find@9"]),
        ("store.put", "resolved_internal", [f"{path}:Store.put", f"{path}:Mem.put"]),
        ("repo.find", "unresolved_internal", []),
        ("thing.go", "unknown", []),
    ]
    assert (sites[0].caller, sites[0].line, sites[0].column) == (
        f"{path}:Service.run",
        23,
        14,
    )


def test_should_resolve_an_imported_nested_class() -> None:
    edges = _edges(
        {
            "app/model/Card.java": """
            package app.model;

            public class Card {
                public static class Limit { public void raise() {} }
            }
            """,
            "app/Service.java": """
            package app;

            import app.model.Card.Limit;

            class Service {
                void run(Limit limit) { limit.raise(); }
            }
            """,
        }
    )

    assert edges == {
        ("app/Service.java:Service.run", "app/model/Card.java:Card.Limit.raise")
    }


def test_should_type_an_enum_constant_by_its_enum() -> None:
    edges = _edges(
        {
            "app/Status.java": """
            package app;

            enum Status {
                ACTIVE, RETIRED;

                String code() { return name(); }
            }
            """,
            "app/View.java": """
            package app;

            class View {
                void run() { Status.RETIRED.code(); }
            }
            """,
        }
    )

    assert edges == {("app/View.java:View.run", "app/Status.java:Status.code")}


def test_should_follow_a_builder_nested_in_its_class() -> None:
    edges = _edges(
        {
            "app/Config.java": """
            package app;

            class Config {
                static Builder builder() { return new Builder(); }

                static class Builder {
                    Builder enabled(boolean on) { return this; }
                    Config build() { return new Config(); }
                }
            }
            """,
            "app/View.java": """
            package app;

            class View {
                void run() { Config.builder().enabled(true).build(); }
            }
            """,
        }
    )

    assert {dst for src, dst in edges if src == "app/View.java:View.run"} == {
        "app/Config.java:Config.builder",
        "app/Config.java:Config.Builder.enabled",
        "app/Config.java:Config.Builder.build",
    }
