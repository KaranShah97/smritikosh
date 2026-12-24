from textwrap import dedent

from tree_sitter import Parser
from tree_sitter_language_pack import get_language

from smritikosh.indexing.extractor import extract_file
from smritikosh.indexing.graph import graph_file, resolve
from smritikosh.models import ParsedFile


def _graph(path: str, source: str, language: str = "python"):
    source = dedent(source)
    tree = Parser(get_language(language)).parse(source.encode())
    parsed = ParsedFile(path=path, language=language, content=source, tree=tree)
    return graph_file(parsed, extract_file(parsed, has_tags_scm=True))


def _edges(files: dict[str, str]) -> set[tuple[str, str]]:
    symbols, calls, imports = [], [], []
    for path, source in files.items():
        s, c, i = _graph(path, source)
        symbols += s
        calls += c
        imports += i
    return {(e.src, e.dst) for e in resolve(set(files), symbols, calls, imports)}


def test_should_name_methods_after_their_class() -> None:
    symbols, _, _ = _graph(
        "a.py",
        """
        class Repo:
            def __init__(self): ...
            def save(self): ...

        def save(): ...
        """,
    )

    assert {(s.id, s.kind, s.parent) for s in symbols} == {
        ("a.py:Repo", "class", None),
        ("a.py:Repo.__init__", "method", "a.py:Repo"),
        ("a.py:Repo.save", "method", "a.py:Repo"),
        ("a.py:save", "function", None),
    }


def test_should_skip_builtins_and_module_level_calls() -> None:
    _, calls, _ = _graph(
        "a.py",
        """
        def run():
            print(len([]))
            helper()

        run()
        """,
    )

    assert [(c.scope, c.name, c.line) for c in calls] == [("a.py:run", "helper", 4)]


def test_should_return_nothing_for_languages_without_refs_query() -> None:
    assert _graph("A.java", "class A { void f() { g(); } }", "java") == ([], [], [])


def test_should_resolve_calls_within_a_file() -> None:
    edges = _edges(
        {
            "a.py": """
            def helper(): ...

            def run():
                helper()
            """
        }
    )

    assert edges == {("a.py:run", "a.py:helper")}


def test_should_resolve_self_calls_to_the_enclosing_class() -> None:
    edges = _edges(
        {
            "a.py": """
            class Cache:
                def update(self): ...

                def refresh(self):
                    self.update()

            class Other:
                def update(self): ...
            """
        }
    )

    assert edges == {("a.py:Cache.refresh", "a.py:Cache.update")}


def test_should_resolve_methods_called_on_a_new_instance() -> None:
    edges = _edges(
        {
            "repo.py": """
            class Repo:
                def save(self): ...
            """,
            "app.py": """
            from repo import Repo

            def run():
                Repo().save()
            """,
        }
    )

    assert edges == {
        ("app.py:run", "repo.py:Repo"),
        ("app.py:run", "repo.py:Repo.save"),
    }


def test_should_follow_inherited_methods_and_super_in_python_order() -> None:
    edges = _edges(
        {
            "base.py": """
            class Root:
                def __init__(self): ...
                def save(self): ...
            """,
            "app.py": """
            from base import Root as Parent
            class Left(Parent): pass
            class Right(Parent):
                def save(self): ...
            class Child(Left, Right):
                def __init__(self): super().__init__()
                def run(self): self.save()
                @classmethod
                def build(cls): cls.save()
            class Override(Child):
                def save(self): super().save()
                def run(self): self.save()
            def go(): Child().save()
            """,
        }
    )
    assert edges == {
        ("app.py:Child.__init__", "base.py:Root.__init__"),
        ("app.py:Child.run", "app.py:Right.save"),
        ("app.py:Child.build", "app.py:Right.save"),
        ("app.py:Override.save", "app.py:Right.save"),
        ("app.py:Override.run", "app.py:Override.save"),
        ("app.py:go", "app.py:Child"),
        ("app.py:go", "app.py:Right.save"),
    }


def test_explicit_super_starts_after_the_named_class() -> None:
    edges = _edges(
        {
            "a.py": """
            class Root:
                def f(self): ...
            class Middle(Root):
                def f(self): ...
            class Child(Middle):
                def run(self): super(Middle, self).f()
                def unknown(self, other): super(Middle, other).f()
                def missing(self): super(Elsewhere, self).f()
            """
        }
    )
    assert edges == {("a.py:Child.run", "a.py:Root.f")}


def test_unknown_bases_after_a_known_base_keep_inherited_lookup() -> None:
    edges = _edges(
        {
            "a.py": """
            class Base:
                def helper(self): ...
            class Svc(Base, ABC, Generic[T]):
                def run(self): self.helper()
            class Late(ABC, Generic[T], Base):
                def run(self): self.helper()
            """
        }
    )
    assert edges == {("a.py:Svc.run", "a.py:Base.helper")}


def test_should_not_guess_through_unknown_bases_or_cycles() -> None:
    edges = _edges(
        {
            "a.py": """
            class Base:
                def save(self): ...
            class Child(External, Base):
                def run(self): self.save()
            class A(B):
                def run(self): self.save()
            class B(A):
                def save(self): ...
            """
        }
    )
    assert not edges


def test_should_follow_instance_calls_to_an_imported_class() -> None:
    edges = _edges(
        {
            "worker.py": """
            class Worker:
                def compute(self): ...
                def persist(self): ...
            """,
            "app.py": """
            from worker import Worker as Processor

            class Handler:
                def run(self):
                    self.worker.compute()
                    self.worker.persist()

                def __init__(self):
                    self.worker: Processor = (
                        Processor()
                    )
            """,
        }
    )

    assert edges == {
        ("app.py:Handler.__init__", "worker.py:Worker"),
        ("app.py:Handler.run", "worker.py:Worker.compute"),
        ("app.py:Handler.run", "worker.py:Worker.persist"),
    }


def test_should_keep_instance_attributes_local_to_their_class() -> None:
    edges = _edges(
        {
            "a.py": """
            class Store:
                def save(self): ...

            class Cache:
                def save(self): ...

            class First:
                def __init__(self): self.repo = Store()
                def run(self): self.repo.save()

            class Second:
                def __init__(self, cache): self.repo: Cache = cache
                def run(self): self.repo.save()
            """
        }
    )

    assert edges == {
        ("a.py:First.__init__", "a.py:Store"),
        ("a.py:First.run", "a.py:Store.save"),
        ("a.py:Second.run", "a.py:Cache.save"),
    }


def test_should_not_guess_instance_methods_after_an_ambiguous_assignment() -> None:
    edges = _edges(
        {
            "a.py": """
            class Store:
                def save(self): ...

            class Cache:
                def save(self): ...

            class Handler:
                def __init__(self):
                    self.repo = Store()
                    self.other = Store()

                def replace(self, value):
                    self.repo = Cache()
                    self.other = value

                def run(self):
                    self.repo.save()
                    self.other.save()
                    self.unknown.save()
            """
        }
    )

    assert not any(src == "a.py:Handler.run" for src, _ in edges)


def test_should_follow_return_types_in_the_defining_module() -> None:
    edges = _edges(
        {
            "store.py": """
            class Repo:
                def save(self): ...
            @instrument
            def load() -> Repo | None: ...
            """,
            "app.py": """
            import store as db
            from store import load
            class Repo:
                def save(self): ...
            def run():
                repo = load()
                repo.save()
            def direct():
                db.load().save()
            """,
        }
    )
    assert edges == {
        (f"app.py:{src}", f"store.py:{dst}")
        for src in ("run", "direct")
        for dst in ("load", "Repo.save")
    }


def test_chained_calls_follow_self_and_stop_at_unknown_results() -> None:
    symbols, calls, imports = _graph(
        "a.py",
        """
        class Base:
            def fetch(self) -> Self: ...
        class Steps(Base):
            def prepare(self): return self
            def end(self): return
            def run(self):
                (self.fetch()
                 .prepare()
                 .end()
                 .fetch())
        """,
    )
    edges = resolve({"a.py"}, symbols, calls, imports)
    assert {(e.line, e.dst) for e in edges} == {
        (8, "a.py:Base.fetch"),
        (9, "a.py:Steps.prepare"),
        (10, "a.py:Steps.end"),
    }


def test_factory_choices_are_possible_not_confirmed() -> None:
    graph = _graph(
        "a.py",
        """
        class Base:
            def run(self): ...
        class A(Base):
            def run(self): ...
        class B(Base):
            def run(self): ...
        class Other(Base):
            def run(self): ...
        class Factory:
            @staticmethod
            def make(kind) -> Base | None:
                match kind:
                    case 1: return A()
                    case 2: return B()
                    case _: return None
        def main(kind):
            job = Factory.make(kind)
            if job:
                job.run()
        """,
    )
    edges = resolve({"a.py"}, *graph)
    assert {(e.dst, e.possible) for e in edges if e.src == "a.py:main"} == {
        ("a.py:Factory.make", False),
        ("a.py:A.run", True),
        ("a.py:B.run", True),
    }


def test_factory_choices_stay_possible_through_fluent_chains() -> None:
    graph = _graph(
        "a.py",
        """
        class Base:
            def prepare(self): return self
            def run(self): ...
        class A(Base):
            def run(self): ...
        class B(Base):
            def run(self): ...
        def choose(flag) -> Base: return A() if flag else B()
        def invoke(flag): choose(flag).prepare().prepare().run()
        def opaque(flag): choose(flag).unknown().run()
        """,
    )
    sites = []
    edges = resolve({"a.py"}, *graph, sites=sites)
    assert {(e.src, e.dst, e.possible) for e in edges if e.dst.endswith("run")} == {
        ("a.py:invoke", "a.py:A.run", True),
        ("a.py:invoke", "a.py:B.run", True),
    }
    [opaque] = [
        s for s in sites if s.caller == "a.py:opaque" and s.name.endswith("run")
    ]
    assert (opaque.status, opaque.targets) == ("unknown", [])


_ABSTRACT_PERSISTERS = """
from abc import ABC, abstractmethod

class BasePersister(ABC):
    @abstractmethod
    def persist(self): ...
    def flush(self): ...
class LegacyPersister:
    def persist(self):
        \"\"\"Subclasses write the rows.\"\"\"
        raise NotImplementedError("subclass")
class AsyncPersister(BasePersister):
    def persist(self): super().persist()
class SyncPersister(BasePersister):
    def persist(self): ...
def make(flag) -> BasePersister:
    return AsyncPersister() if flag else SyncPersister()
"""


def test_injected_abstract_dependency_is_not_a_confirmed_target() -> None:
    graph = _graph(
        "a.py",
        _ABSTRACT_PERSISTERS
        + """
class Preprocessor:
    def __init__(self, persister: BasePersister, legacy: LegacyPersister):
        self.persister = persister
        self.legacy = legacy
    def save(self): self.persister.persist()
    def flush(self): self.persister.flush()
    def legacy_save(self): self.legacy.persist()
""",
    )
    sites = []
    edges = resolve({"a.py"}, *graph, sites=sites)
    assert {(e.src, e.dst) for e in edges if "Preprocessor" in e.src} == {
        ("a.py:Preprocessor.flush", "a.py:BasePersister.flush"),
    }
    status = {
        s.caller: (s.status, s.targets)
        for s in sites
        if s.name.endswith("persist") and s.caller != "a.py:AsyncPersister.persist"
    }
    assert status == {
        "a.py:Preprocessor.save": ("unresolved_internal", []),
        "a.py:Preprocessor.legacy_save": ("unresolved_internal", []),
    }


def test_super_call_into_an_abstract_declaration_is_not_confirmed() -> None:
    edges = _edges({"a.py": _ABSTRACT_PERSISTERS})
    assert not {dst for src, dst in edges if src == "a.py:AsyncPersister.persist"}


def test_factory_over_an_abstract_base_keeps_concrete_alternatives() -> None:
    graph = _graph(
        "a.py",
        _ABSTRACT_PERSISTERS + "def run(flag): make(flag).persist()\n",
    )
    edges = resolve({"a.py"}, *graph)
    assert {(e.dst, e.possible) for e in edges if e.src == "a.py:run"} == {
        ("a.py:make", False),
        ("a.py:AsyncPersister.persist", True),
        ("a.py:SyncPersister.persist", True),
    }


_SHADOWED_FACTORY = """
class A:
    def run(self): ...
class B:
    def run(self): ...
def make():
    return A()
"""


def test_shadowed_factory_does_not_confirm_a_chained_call() -> None:
    graph = _graph(
        "a.py",
        _SHADOWED_FACTORY
        + """
def execute(make):
    make().run()
def inline():
    (lambda make: make().run())(lambda: B())
def reassigned():
    make = lambda: B()
    make().run()
""",
    )
    sites = []
    edges = resolve({"a.py"}, *graph, sites=sites)
    assert {(e.src, e.dst) for e in edges if e.dst.endswith("run")} == set()
    assert {(s.caller, s.status) for s in sites if s.name.endswith("run")} == {
        ("a.py:execute", "unknown"),
        ("a.py:inline", "unknown"),
        ("a.py:reassigned", "unknown"),
    }


def test_shadowed_factory_does_not_type_an_assigned_result() -> None:
    graph = _graph(
        "a.py",
        _SHADOWED_FACTORY
        + """
def execute(make):
    obj = make()
    obj.run()
def unshadowed():
    obj = make()
    obj.run()
""",
    )
    sites = []
    edges = resolve({"a.py"}, *graph, sites=sites)
    assert {(e.src, e.dst) for e in edges if e.dst.endswith("run")} == {
        ("a.py:unshadowed", "a.py:A.run"),
    }
    [shadowed] = [s for s in sites if s.caller == "a.py:execute" and "run" in s.name]
    assert (shadowed.status, shadowed.targets) == ("unknown", [])


def test_awaited_self_keeps_the_receiver_class() -> None:
    edges = _edges(
        {
            "a.py": """
            class Base:
                async def get(self): return self
                def act(self): ...
            class Impl(Base):
                def act(self): ...
                async def run(self): (await self.get()).act()
                async def parent(self): (await super().get()).act()
            async def outside(impl: Impl): (await impl.get()).act()
            """
        }
    )
    assert {(src, dst) for src, dst in edges if dst.endswith("act")} == {
        ("a.py:Impl.run", "a.py:Impl.act"),
        ("a.py:Impl.parent", "a.py:Impl.act"),
        ("a.py:outside", "a.py:Impl.act"),
    }


def test_factory_can_select_a_class_or_return_a_callable() -> None:
    graph = _graph(
        "a.py",
        """
        class A:
            def __call__(self): ...
        class B:
            def __call__(self): ...
        def select(flag):
            return A if flag else B
        def make(flag):
            handler_type = select(flag)
            return handler_type()
        def run(flag):
            handler = make(flag)
            handler()
        """,
    )
    edges = resolve({"a.py"}, *graph)
    assert {(e.src, e.dst) for e in edges if e.possible} == {
        ("a.py:run", "a.py:A.__call__"),
        ("a.py:run", "a.py:B.__call__"),
    }


def test_should_not_guess_methods_on_a_returned_value() -> None:
    edges = _edges(
        {
            "a.py": """
            class Repo:
                def save(self): ...

            def make_repo(): ...

            def run():
                make_repo().save()
            """
        }
    )

    assert edges == {("a.py:run", "a.py:make_repo")}


def test_local_instances_are_scoped_and_require_a_known_assignment() -> None:
    edges = _edges(
        {
            "a.py": """
            class Repo:
                def save(self): ...
            class Cache:
                def save(self): ...
            def run():
                obj = (Repo())
                obj.save()
            def another():
                obj = Cache()
                obj.save()
            def ambiguous(flag):
                if flag:
                    obj = Repo()
                else:
                    obj = Cache()
                obj.save()
            def unknown(obj):
                obj.save()
            def later():
                obj.save()
                obj = Repo()
            """
        }
    )
    assert {(src, dst) for src, dst in edges if dst.endswith(".save")} == {
        ("a.py:run", "a.py:Repo.save"),
        ("a.py:another", "a.py:Cache.save"),
    }


def test_typed_receivers_follow_injection_but_not_containers_or_unions() -> None:
    edges = _edges(
        {
            "app.py": """
            class Repo:
                def save(self): ...
            class Handler:
                def __init__(self: Self, db: Optional[Repo], cache):
                    self.db = db
                    self.cache: Final[Repo] = cache
                def store(self: Self): self.db.save()
                def cache_result(self): self.cache.save()
            def run(db: Repo | None = None): db.save()
            def other(db: typing.Optional["Repo"]): db.save()
            def ambiguous(db: Repo | Handler): db.save()
            def unsupported(db: list[Repo]): db.save()
            """
        }
    )
    assert edges == {
        (f"app.py:{src}", "app.py:Repo.save")
        for src in ("Handler.store", "Handler.cache_result", "run", "other")
    }


def test_should_not_guess_the_target_of_an_untyped_receiver() -> None:
    edges = _edges(
        {
            "a.py": """
            class Client:
                def send(self): ...

            def run(client):
                client.send()
            """
        }
    )

    assert edges == set()


def test_should_resolve_methods_on_elements_of_typed_collections() -> None:
    edges = _edges(
        {
            "models.py": """
            class Metric:
                def reset(self): ...
                def update(self): ...
            """,
            "app.py": """
            from models import Metric as Row
            def run(batch: Sequence[Row]):
                rows: list[Row] = []
                for row in rows:
                    row.reset()
                    row.update()
                rows.reset()
                for item in batch:
                    item.update()
            def unknown(batch: list[Row | Other]):
                for row in batch:
                    row.reset()
            def mapping(batch: dict[str, Row]):
                for row in batch:
                    row.reset()
            """,
        }
    )
    assert edges == {
        ("app.py:run", "models.py:Metric.reset"),
        ("app.py:run", "models.py:Metric.update"),
    }


def test_conflicting_collection_types_make_loop_items_unknown() -> None:
    edges = _edges(
        {
            "a.py": """
            class A:
                def save(self): ...
            class B:
                def save(self): ...
            def branches(flag):
                if flag:
                    rows: list[A] = []
                else:
                    rows: list[B] = []
                for row in rows: row.save()
            def untyped_then_typed(flag, other, items: list[A]):
                if flag:
                    rows = other
                else:
                    rows: list[A] = items
                for row in rows: row.save()
            def consistent(flag):
                if flag:
                    rows: list[A] = []
                else:
                    rows: list[A] = [A()]
                for row in rows: row.save()
            """
        }
    )
    assert {src for src, dst in edges if dst.endswith("save")} == {"a.py:consistent"}


def test_loop_types_do_not_leak_between_loops() -> None:
    symbols, calls, imports = _graph(
        "app.py",
        """
        class A:
            def save(self): ...
        class B:
            def save(self): ...
        def run(first: list[A], second: list[B], unknown):
            for item in first: item.save()
            for item in second: item.save()
            for item in unknown: item.save()
            item.save()
        """,
    )
    edges = resolve({"app.py"}, symbols, calls, imports)
    assert {(e.line, e.dst) for e in edges} == {
        (7, "app.py:A.save"),
        (8, "app.py:B.save"),
    }


def test_module_instances_resolve_locally_and_through_import_aliases() -> None:
    edges = _edges(
        {
            "recorders.py": "class Recorder:\n    def count(self): ...",
            "metrics.py": """
            from recorders import Recorder as R
            metrics: Final[R] = R()
            def local(): metrics.count()
            """,
            "client.py": """
            import metrics as stats
            from metrics import metrics as recorder
            def send(): recorder.count()
            def receive(): stats.metrics.count()
            def shadow(recorder): recorder.count()
            def replace():
                recorder = None
                recorder.count()
            """,
        }
    )
    assert edges == {
        (src, "recorders.py:Recorder.count")
        for src in ("metrics.py:local", "client.py:send", "client.py:receive")
    }


def test_names_bound_inside_a_function_hide_module_level_names() -> None:
    edges = _edges(
        {
            "user.py": "def save(): ...",
            "a.py": """
            import user
            class A:
                def run(self): ...
            repo = A()
            err = A()
            def send(): ...
            def caught():
                try: pass
                except Exception as err: err.run()
            def mapped(items): map(lambda repo: repo.run(), items)
            def comprehended(users): [user.save() for user in users]
            def generated(items): list(repo.run() for _, repo in items)
            def keyed(items): {k: repo.run() for k, repo in items}
            def opened():
                with open("x") as repo: repo.run()
            def looped(items):
                for _, repo in items: repo.run()
            def assigned(get):
                if (repo := get()): repo.run()
            def called(send): send()
            def lambda_called(items): map(lambda send: send(), items)
            """,
        }
    )
    assert edges == set()


def test_expression_names_do_not_leak_outside_the_expression() -> None:
    edges = _edges(
        {
            "a.py": """
            class A:
                def run(self): ...
            repo = A()
            def after(items):
                map(lambda repo: repo, items)
                repo.run()
            def before(users):
                repo.run()
                [repo for repo in users]
            """
        }
    )
    assert edges == {("a.py:after", "a.py:A.run"), ("a.py:before", "a.py:A.run")}


def test_module_instances_require_unambiguous_class_bindings() -> None:
    edges = _edges(
        {
            "app.py": """
            class Repo:
                def save(self): ...
            client = Repo()
            client = unknown
            def build(): ...
            other = build()
            def run():
                client.save()
                other.save()
            """
        }
    )
    assert not edges


def test_unpack_awaited_tuple_by_position_in_the_defining_namespace() -> None:
    edges = _edges(
        {
            "service.py": """
            class Repo:
                def run(self): ...
            class Cache:
                def run(self): ...
            async def build() -> tuple[Repo, dict[str, int], Cache]: ...
            """,
            "client.py": """
            from service import build
            class Repo:
                def run(self): ...
            async def first():
                repo, _, _ = await build()
                repo.run()
            async def last():
                (_, _, cache) = (await build())
                cache.run()
            async def wrong_size():
                repo, _ = await build()
                repo.run()
            def missing_await():
                repo, _, _ = build()
                repo.run()
            """,
        }
    )
    assert {(src, dst) for src, dst in edges if dst.endswith(".run")} == {
        ("client.py:first", "service.py:Repo.run"),
        ("client.py:last", "service.py:Cache.run"),
    }


def test_sync_tuple_and_direct_async_method_results() -> None:
    edges = _edges(
        {
            "a.py": """
            class Repo:
                def run(self): ...
            class Client:
                async def load(self) -> Repo: return Repo()
                async def start(self):
                    repo = await self.load()
                    repo.run()
                async def direct(self): (await self.load()).run()
                def wrong(self): self.load().run()
            async def injected(client: Client):
                repo = await client.load()
                repo.run()
            def pair() -> Tuple[int, Repo]: ...
            def unpack():
                _, repo = pair()
                repo.run()
            def literal():
                repo, _ = Repo(), 0
                repo.run()
            def dynamic():
                repo, *rest = pair()
                repo.run()
            """
        }
    )
    assert {src for src, dst in edges if dst == "a.py:Repo.run"} == {
        "a.py:Client.start",
        "a.py:Client.direct",
        "a.py:injected",
        "a.py:unpack",
        "a.py:literal",
    }


def test_should_follow_from_imports() -> None:
    edges = _edges(
        {
            "pkg/__init__.py": "",
            "pkg/models.py": """
            class User:
                def load(self): ...

            def make(): ...
            """,
            "app.py": """
            from pkg.models import User, make as build

            def run():
                User()
                User.load()
                build()
            """,
        }
    )

    assert edges == {
        ("app.py:run", "pkg/models.py:User"),
        ("app.py:run", "pkg/models.py:User.load"),
        ("app.py:run", "pkg/models.py:make"),
    }


def test_should_follow_module_aliases() -> None:
    edges = _edges(
        {
            "pkg/__init__.py": "",
            "pkg/util.py": "def slugify(): ...",
            "a.py": """
            import pkg.util as u

            def run():
                u.slugify()
            """,
            "b.py": """
            from pkg import util

            def run():
                util.slugify()
            """,
        }
    )

    assert edges == {
        ("a.py:run", "pkg/util.py:slugify"),
        ("b.py:run", "pkg/util.py:slugify"),
    }


def test_should_follow_relative_imports_under_a_source_root() -> None:
    edges = _edges(
        {
            "src/pkg/__init__.py": "",
            "src/pkg/util.py": "def slugify(): ...",
            "src/pkg/api/__init__.py": "",
            "src/pkg/api/views.py": """
            from ..util import slugify
            from .. import util

            def index():
                slugify()

            def detail():
                util.slugify()
            """,
        }
    )

    assert edges == {
        ("src/pkg/api/views.py:index", "src/pkg/util.py:slugify"),
        ("src/pkg/api/views.py:detail", "src/pkg/util.py:slugify"),
    }


def test_should_not_resolve_a_name_that_is_not_imported() -> None:
    edges = _edges(
        {
            "a.py": """
            def run(callback):
                callback()
            """,
            "b.py": "def callback(): ...",
        }
    )

    assert edges == set()


def test_should_not_fall_back_when_the_import_is_external() -> None:
    edges = _edges(
        {
            "client.py": "def get(): ...",
            "app.py": """
            from requests import get

            def run():
                get()
            """,
        }
    )

    assert edges == set()
