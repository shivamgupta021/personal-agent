from pydantic_ai.models.openai import OpenAIResponsesModelSettings

from redress import constants


def model_settings(max_tokens: int) -> OpenAIResponsesModelSettings:
    return OpenAIResponsesModelSettings(max_tokens=max_tokens,
                                        openai_reasoning_summary=constants.REASONING_SUMMARY)
