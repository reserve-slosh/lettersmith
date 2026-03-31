"""Tests for SonnetClient — mocked Anthropic client, no real API calls."""

import json
from unittest.mock import AsyncMock, MagicMock

import anthropic
import pytest

from app.catalog import build_catalog
from app.sonnet_client import (
    LetterContent,
    LetterGenerationError,
    SonnetClient,
    ToolCallError,
)


# ---------------------------------------------------------------------------
# Helper: mock response factories (also available via conftest imports)
# ---------------------------------------------------------------------------

def make_tool_use_response(keys: list[str]) -> MagicMock:
    """Return a mock Anthropic response with stop_reason=tool_use."""
    tool_use_block = MagicMock()
    tool_use_block.type = "tool_use"
    tool_use_block.id = "toolu_01"
    tool_use_block.name = "get_knowledge_fields"
    tool_use_block.input = {"keys": keys}

    response = MagicMock()
    response.stop_reason = "tool_use"
    response.content = [tool_use_block]
    return response


def make_final_response(
    subject: str, body: str, recipient_id: str | None = None
) -> MagicMock:
    """Return a mock Anthropic response with JSON letter content."""
    payload = json.dumps(
        {
            "subject": subject,
            "body": body,
            "recipient_entry_id": recipient_id,
        }
    )
    text_block = MagicMock()
    text_block.type = "text"
    text_block.text = payload

    response = MagicMock()
    response.stop_reason = "end_turn"
    response.content = [text_block]
    return response


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_client() -> MagicMock:
    client = MagicMock(spec=anthropic.AsyncAnthropic)
    client.messages = MagicMock()
    client.messages.create = AsyncMock()
    return client


@pytest.fixture
def sonnet_client(mock_client, adapter) -> SonnetClient:
    return SonnetClient(anthropic_client=mock_client, knowledge_adapter=adapter)


@pytest.fixture
def sample_catalog(adapter):
    entries = adapter.list_entries()
    return build_catalog(entries)


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_generate_letter_happy_path(sonnet_client, mock_client, sample_catalog):
    mock_client.messages.create.side_effect = [
        make_tool_use_response(["sender.name", "telekom_mobil.phone"]),
        make_final_response("Kündigung Mobilfunkvertrag", "Sehr geehrte Damen und Herren,\n..."),
    ]
    result = await sonnet_client.generate_letter(
        intent="Ich möchte meinen Mobilfunkvertrag kündigen",
        catalog=sample_catalog,
    )
    assert isinstance(result, LetterContent)
    assert result.subject == "Kündigung Mobilfunkvertrag"
    assert "Sehr geehrte" in result.body


@pytest.mark.asyncio
async def test_requested_keys_populated(sonnet_client, mock_client, sample_catalog):
    mock_client.messages.create.side_effect = [
        make_tool_use_response(["sender.name", "telekom_mobil.phone"]),
        make_final_response("Betreff", "Body"),
    ]
    result = await sonnet_client.generate_letter("intent", sample_catalog)
    assert "sender.name" in result.requested_keys
    assert "telekom_mobil.phone" in result.requested_keys


@pytest.mark.asyncio
async def test_missing_keys_populated_for_null_fields(
    sonnet_client, mock_client, sample_catalog
):
    mock_client.messages.create.side_effect = [
        make_tool_use_response(["telekom_mobil.email"]),  # email is None in fixture
        make_final_response("Betreff", "Body"),
    ]
    result = await sonnet_client.generate_letter("intent", sample_catalog)
    assert "telekom_mobil.email" in result.missing_keys


@pytest.mark.asyncio
async def test_subject_and_body_extracted(sonnet_client, mock_client, sample_catalog):
    mock_client.messages.create.side_effect = [
        make_tool_use_response(["sender.name"]),
        make_final_response("Mein Betreff", "Mein Brieftext"),
    ]
    result = await sonnet_client.generate_letter("intent", sample_catalog)
    assert result.subject == "Mein Betreff"
    assert result.body == "Mein Brieftext"


# ---------------------------------------------------------------------------
# Tool call resolution
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_resolves_sender_name(sonnet_client, mock_client, sample_catalog, adapter):
    mock_client.messages.create.side_effect = [
        make_tool_use_response(["sender.name"]),
        make_final_response("S", "B"),
    ]
    await sonnet_client.generate_letter("intent", sample_catalog)
    # The second call should have received the resolved value
    second_call_messages = mock_client.messages.create.call_args_list[1][1]["messages"]
    tool_result_content = second_call_messages[-1]["content"][0]
    resolved = json.loads(tool_result_content["content"])
    assert resolved["sender.name"] == "Flemming Muster"


@pytest.mark.asyncio
async def test_resolves_null_field_to_none(sonnet_client, mock_client, sample_catalog):
    mock_client.messages.create.side_effect = [
        make_tool_use_response(["telekom_mobil.email"]),
        make_final_response("S", "B"),
    ]
    await sonnet_client.generate_letter("intent", sample_catalog)
    second_call_messages = mock_client.messages.create.call_args_list[1][1]["messages"]
    tool_result_content = second_call_messages[-1]["content"][0]
    resolved = json.loads(tool_result_content["content"])
    assert resolved["telekom_mobil.email"] is None


@pytest.mark.asyncio
async def test_unknown_key_resolves_to_none(sonnet_client, mock_client, sample_catalog):
    mock_client.messages.create.side_effect = [
        make_tool_use_response(["xyz.abc"]),
        make_final_response("S", "B"),
    ]
    result = await sonnet_client.generate_letter("intent", sample_catalog)
    assert "xyz.abc" in result.missing_keys


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_raises_tool_call_error_when_no_tool_use(
    sonnet_client, mock_client, sample_catalog
):
    no_tool_response = MagicMock()
    no_tool_response.stop_reason = "end_turn"
    no_tool_response.content = []
    mock_client.messages.create.return_value = no_tool_response

    with pytest.raises(ToolCallError):
        await sonnet_client.generate_letter("intent", sample_catalog)


@pytest.mark.asyncio
async def test_raises_letter_generation_error_on_bad_json(
    sonnet_client, mock_client, sample_catalog
):
    bad_text_block = MagicMock()
    bad_text_block.type = "text"
    bad_text_block.text = "This is not JSON at all"

    bad_final = MagicMock()
    bad_final.stop_reason = "end_turn"
    bad_final.content = [bad_text_block]

    mock_client.messages.create.side_effect = [
        make_tool_use_response(["sender.name"]),
        bad_final,
    ]
    with pytest.raises(LetterGenerationError):
        await sonnet_client.generate_letter("intent", sample_catalog)


@pytest.mark.asyncio
async def test_raises_letter_generation_error_on_api_error(
    sonnet_client, mock_client, sample_catalog
):
    mock_client.messages.create.side_effect = anthropic.APIStatusError(
        "server error",
        response=MagicMock(status_code=500, headers={}),
        body={"error": {"type": "server_error"}},
    )
    with pytest.raises(LetterGenerationError):
        await sonnet_client.generate_letter("intent", sample_catalog)


@pytest.mark.asyncio
async def test_empty_catalog_still_calls_api(sonnet_client, mock_client):
    mock_client.messages.create.side_effect = [
        make_tool_use_response([]),
        make_final_response("S", "B"),
    ]
    result = await sonnet_client.generate_letter("intent", catalog=[])
    assert mock_client.messages.create.call_count == 2
    assert isinstance(result, LetterContent)


# ---------------------------------------------------------------------------
# recipient_entry_id
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_recipient_entry_id_in_result(sonnet_client, mock_client, sample_catalog):
    mock_client.messages.create.side_effect = [
        make_tool_use_response(["sender.name"]),
        make_final_response("S", "B", recipient_id="telekom_mobil"),
    ]
    result = await sonnet_client.generate_letter("intent", sample_catalog)
    assert result.recipient_id == "telekom_mobil"


@pytest.mark.asyncio
async def test_recipient_entry_id_null_in_result(
    sonnet_client, mock_client, sample_catalog
):
    mock_client.messages.create.side_effect = [
        make_tool_use_response(["sender.name"]),
        make_final_response("S", "B", recipient_id=None),
    ]
    result = await sonnet_client.generate_letter("intent", sample_catalog)
    assert result.recipient_id is None
