import os
from dotenv import load_dotenv
from google import genai
from google.genai import types
from qdrant_client import QdrantClient

load_dotenv(override=True)

QDRANT_ENDPOINT = os.getenv("qdrant_endpoint") or os.getenv("QDRANT_ENDPOINT")
QDRANT_API_KEY = os.getenv("qdrant_api_key") or os.getenv("QDRANT_API_KEY")

EMBEDDING_MODEL = "gemini-embedding-2"
EMBEDDING_DIM = 768

gemini_client = genai.Client(
    vertexai=True,
    project="turing-clover-465507-t9",
    location="global",
)
qdrant_client = QdrantClient(url=QDRANT_ENDPOINT, api_key=QDRANT_API_KEY)


def embed_query(query: str) -> list[float]:
    response = gemini_client.models.embed_content(
        model=EMBEDDING_MODEL,
        contents=f"task: search result | query: {query}",
        config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIM),
    )
    return response.embeddings[0].values