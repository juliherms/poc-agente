import pytest

from card_agent.configuracao import Configuracoes, obter_configuracoes


def test_falha_na_inicializacao_sem_chave(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        obter_configuracoes()


def test_carrega_da_variavel_de_ambiente_com_padroes() -> None:
    config = obter_configuracoes()
    assert config.openai_model == "gpt-4o-mini"
    assert config.max_answer_attempts == 2
    assert config.max_history_messages == 10


def test_chave_nao_aparece_no_repr(config: Configuracoes) -> None:
    assert "sk-chave-de-teste-123" not in repr(config)
    assert "sk-chave-de-teste-123" not in str(config)


def test_carrega_do_arquivo_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pytest.TempPathFactory
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-do-arquivo\nMAX_HISTORY_MESSAGES=3\n")  # type: ignore[operator]
    config = obter_configuracoes()
    assert config.openai_api_key.get_secret_value() == "sk-do-arquivo"
    assert config.max_history_messages == 3
