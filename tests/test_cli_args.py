from unittest import mock

import pytest

import bbbot.__main__ as m


@pytest.mark.parametrize("argv,cmd", [(["valuetest", "--at=10am"], "valuetest"), (["mine", "--class3"], "mine"),
                                      (["mine", "--shuffles=3"], "mine"), (["picks", "--tomorrow"], "picks"),
                                      (["valuetest", "--years", "--at=10am"], "valuetest")])
def test_cli_accepts_job_flags(argv, cmd):
    called = []
    with mock.patch.object(m, "Config") as cfg, mock.patch.object(m, f"cmd_{cmd}", lambda c: called.append(c)):
        cfg.from_env.return_value = cfg
        try:
            m.main(argv)
        except SystemExit as e:
            assert e.code in (0, None), f"argparse rejected {argv}"
    assert called
