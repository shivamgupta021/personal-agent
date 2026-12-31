from pydantic_ai.models.openai import OpenAIResponsesModelSettings

from redress import constants


def model_settings(agent: str, max_tokens: int) -> OpenAIResponsesModelSettings:
    # Without a cache key the subscription backend caches nothing.
    return OpenAIResponsesModelSettings(max_tokens=max_tokens, openai_prompt_cache_key=f'redress-{agent}',
                                        openai_reasoning_summary=constants.REASONING_SUMMARY)
