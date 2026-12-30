from click.testing import CliRunner

from prism.cli.main import cli


def test_response_provider_selection(monkeypatch):
    seen = []

    async def capture(request, provider_names, verifier_models):
        seen.append((request.artifact.type.value, provider_names))
        raise SystemExit(0)

    monkeypatch.setattr("prism.cli.main._run_verify", capture)
    result = CliRunner().invoke(cli, [
        "verify", "--type", "response", "-a", "answer", "-i", "check",
        "--caller-family", "openai", "--provider", "local-sycophancy",
    ])
    assert result.exit_code == 0, result.output
    assert seen == [("response", ("local-sycophancy",))]
