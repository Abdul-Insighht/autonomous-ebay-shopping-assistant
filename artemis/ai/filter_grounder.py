"""Optional screenshot grounding; never treats a visual tap as selection evidence."""
import json
import httpx
from artemis.core.config import settings


async def locate_control(screenshot, labels, width, height):
    if not settings.GEMINI_API_KEY or not screenshot:
        return None
    data = screenshot.split(",", 1)[-1]
    prompt = ("Locate exactly one visible UI control matching one of these labels: "
              + json.dumps(list(labels)) +
              '. Return JSON {"found":boolean,"label":string,"x":number,"y":number}. '
              'x/y are percentages 0..100 of this full screenshot. If absent or ambiguous, found=false. '
              'Do not infer off-screen controls or substitute different options.')
    payload = {"contents": [{"parts": [{"text": prompt},
                {"inlineData": {"mimeType": "image/png", "data": data}}]}],
               "generationConfig": {
                   "temperature": 0,
                   "responseMimeType": "application/json",
               }}
    try:
        from backend.ai.llm_gateway import LLMTaskTier, llm_gateway
        result = await llm_gateway.generate_multimodal_json(
            parts=[{"text": prompt}, {"inlineData": {"mimeType": "image/png", "data": data}}],
            tier=LLMTaskTier.FAST,
            temperature=0.0,
            timeout_s=3.5,
            caller="filter_grounder",
        )
        if not result or result.get("found") is not True or result.get("label", "").casefold() not in {v.casefold() for v in labels}:
            return None
        x, y = float(result["x"]), float(result["y"])
        if 0 < x < 100 and 0 < y < 100:
            return {
                "text": result["label"],
                "bounds": f"[{int(x*width/100)-1},{int(y*height/100)-1}][{int(x*width/100)+1},{int(y*height/100)+1}]",
                "locator_method": "vision",
                "enabled": True,
            }
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return None
    return None
