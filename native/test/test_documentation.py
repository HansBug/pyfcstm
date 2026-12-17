"""Keep the CPython API inspectable on every supported interpreter."""

import doctest
import inspect

import pyfcstm_native
from pyfcstm_native import _driver


def test_documented_modules_and_objects(library):
    start = (None, (None, None), (None,))
    session = library.create(start)
    packet = library.pack(((start, 0, ()),), True)
    results = library.run_cases(packet, (), False, False, False)
    binding = session.bind(0, (0, 1), ())
    for obj in (pyfcstm_native, _driver, type(library), type(session), type(packet),
                type(results), type(binding.__self__)):
        assert obj.__doc__ and len(obj.__doc__.splitlines()) > 1, obj
    for descriptor in (type(session).count, type(results).first_error):
        assert ":type: int" in descriptor.__doc__, descriptor
    session.close()


def test_positional_signatures_and_parameter_docs(library):
    start = (None, (None, None), (None,))
    session = library.create(start)
    results = library.run_cases(library.pack((), True), (), False, False, False)
    calls = {
        _driver.open_model: "path key layout",
        _driver.release_version: "",
        library.create: "start",
        library.pack: "cases independent",
        library.run_cases: "packet selection record transitions stop",
        session.run_many: "packet selection record transitions stop",
        session.bind: "output order choices",
        session.bind(0, (0, 1), ()): "row",
        session.enable_fast: "enabled",
        session.begin: "inputs events",
        session.finish: "commit",
        session.snapshot: "",
        session.close: "",
        results.item: "index",
    }
    for method, arguments in calls.items():
        doc = method.__doc__
        assert doc and ":return:" in doc and ":rtype:" in doc, method
        params = inspect.signature(method).parameters
        assert tuple(params) == tuple(arguments.split()), method
        for name, param in params.items():
            assert param.kind == inspect.Parameter.POSITIONAL_ONLY
            assert f":param {name}:" in doc and f":type {name}:" in doc, method
    session.close()


def test_installation_example():
    result = doctest.testmod(pyfcstm_native)
    assert result.attempted and not result.failed


def test_driver_example(driver_image):
    path, key, layout = driver_image
    namespace = dict(path=path, key=key, layout=layout)
    test = doctest.DocTestParser().get_doctest(
        _driver.__doc__, namespace, "native driver", _driver.__file__, 0
    )
    result = doctest.DocTestRunner().run(test)
    assert result.attempted and not result.failed
