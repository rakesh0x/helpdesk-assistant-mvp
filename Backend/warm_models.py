"""Download the embedding and reranker models ahead of time.

Run at build time on Render so the first question after a cold start doesn't
wait for a ~150 MB download. Set FASTEMBED_CACHE_PATH to a folder inside the
project so the files survive from the build into the running service.
"""
from embeddings import embed_query, rerank_scores

if __name__ == "__main__":
    embed_query("warm up")
    rerank_scores("warm up", ["warm up"])
    print("models ready")
