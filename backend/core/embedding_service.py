"""
Embedding Generation Service

Provides AI embedding generation for semantic search and vector storage.
Supports multiple embedding providers:
- FastEmbed (default, local, fast) - BAAI/bge-small-en-v1.5, BAAI/bge-base-en-v1.5
- OpenAI (cloud, high quality) - text-embedding-3-small, text-embedding-3-large
- Cohere (cloud, multilingual) - embed-english-v3.0, embed-multilingual-v3.0

Usage:
    service = EmbeddingService()
    embedding = await service.generate_embedding("Hello world")
    # Returns: [0.123, -0.456, ...] (vector of floats)

Performance:
    FastEmbed: ~10-20ms per document (local)
    OpenAI: ~100-300ms per document (cloud)
    Cohere: ~150-400ms per document (cloud)
"""

import asyncio
import logging
import os
import threading
from typing import Any, Dict, List, Optional, Tuple, Union, TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np
from functools import lru_cache
from datetime import datetime
from sqlalchemy.orm import Session
from core.llm_service import LLMService

logger = logging.getLogger(__name__)

try:
    import numpy as np
    NUMPY_AVAILABLE = True
except ImportError:
    np = None  # type: ignore
    NUMPY_AVAILABLE = False
    logger.warning("NumPy not available, some features will be limited")


def local_embedding_files_only() -> bool:
    """Whether model loading is explicitly restricted to local files."""
    return any(
        os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}
        for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")
    )


class EmbeddingProvider:
    """Supported embedding providers"""
    FASTEMBED = "fastembed"  # Default: Fast, local, ONNX-based
    LOCAL = "local"          # Alias for fastembed
    OPENAI = "openai"        # Cloud: High quality
    COHERE = "cohere"        # Cloud: Multilingual support


class EmbeddingService:
    """
    Service for generating AI embeddings.

    Features:
    - FastEmbed as default (10-20ms per doc, local, lightweight)
    - OpenAI/Cohere cloud options for higher quality
    - Batch embedding generation
    - Text preprocessing
    - Error handling and retries
    - Automatic model caching (FastEmbed)
    """

    # One FastEmbed client per model name, shared by every EmbeddingService
    # instance (graphrag, the lancedb handler and the memory assembler each
    # construct their own service). Loading is a multi-second blocking ONNX
    # init; per-instance loading paid it once per consumer wherever the first
    # embedding happened — startup warm() only reached one of them.
    _FASTEMBED_CLIENTS: Dict[str, Any] = {}
    _FASTEMBED_LOAD_LOCK = threading.Lock()

    def __init__(
        self,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None,
        workspace_id: Optional[str] = None,
        tenant_id: Optional[str] = None
    ):
        """
        Initialize embedding service.

        Args:
            provider: Embedding provider (default: "fastembed")
                - "fastembed" - Fast, local ONNX-based embeddings (recommended)
                - "openai" - Cloud-based OpenAI embeddings
                - "cohere" - Cloud-based Cohere embeddings
            model: Model name (default: provider's recommended model)
            config: Additional configuration (API keys, etc.)
            workspace_id: Workspace ID for multi-tenant isolation
            tenant_id: Legacy alias for workspace_id
        """
        self.provider = provider or os.getenv(
            "EMBEDDING_PROVIDER",
            EmbeddingProvider.FASTEMBED  # Changed default to FastEmbed
        )
        self.config = config or {}
        self._client = None
        
        self.workspace_id = workspace_id or "default"
        self.tenant_id = tenant_id or "default"

        # Set default models
        self.model = model or self._get_default_model()

        # Validate and Normalize provider
        if self.provider == EmbeddingProvider.LOCAL:
            self.provider = EmbeddingProvider.FASTEMBED

        if self.provider not in [
            EmbeddingProvider.FASTEMBED,
            EmbeddingProvider.OPENAI,
            EmbeddingProvider.COHERE
        ]:
            raise ValueError(f"Unknown embedding provider: {self.provider}")

        # FastEmbed coarse search infrastructure
        self._fastembed_cache = {}  # Simple dict cache (LRU logic manual)
        self._fastembed_cache_order = []  # Track access order for LRU eviction
        self._fastembed_cache_max = 1000  # Max cache size

        # Initialize LLMService (for cloud providers or advanced routing)
        self.llm_service = LLMService(
            workspace_id=self.workspace_id,
            tenant_id=self.tenant_id
        )

        # Logging
        logger.info(
            f"Initialized EmbeddingService: provider={self.provider}, model={self.model}, workspace={self.workspace_id}"
        )

    @staticmethod
    def default_fastembed_model() -> str:
        """The default local embedding model, env-overridable. Kept next to
        _get_default_model as the single source of truth; consumers that must
        NOT construct an EmbeddingService instance (its __init__ also builds
        an LLMService) read this directly — e.g. the playbook dense-recall
        embedder."""
        return os.getenv(
            "FASTEMBED_MODEL",
            "BAAI/bge-small-en-v1.5"  # Fast, good quality, 384 dimensions
        )

    def _get_default_model(self) -> str:
        """Get default model for provider"""
        defaults = {
            EmbeddingProvider.FASTEMBED: self.default_fastembed_model(),
            EmbeddingProvider.OPENAI: os.getenv(
                "OPENAI_EMBEDDING_MODEL",
                "text-embedding-3-small"  # 1536 dimensions
            ),
            EmbeddingProvider.COHERE: "embed-english-v3.0"  # 1024 dimensions
        }
        return defaults.get(self.provider, "BAAI/bge-small-en-v1.5")

    async def generate_embedding(self, text: str) -> List[float]:
        """
        Generate embedding for a single text string.

        Args:
            text: Text to embed

        Returns:
            List of floats representing the embedding vector

        Raises:
            Exception: If embedding generation fails
        """
        try:
            # Preprocess text
            processed_text = self._preprocess_text(text)

            # Generate embedding based on provider
            if self.provider == EmbeddingProvider.FASTEMBED:
                embedding = await self._generate_fastembed_embedding(processed_text)
            elif self.provider in [EmbeddingProvider.OPENAI, EmbeddingProvider.COHERE]:
                # Both OpenAI and Cohere are now unified in LLMService
                embedding = await self.llm_service.generate_embedding(
                    text=processed_text,
                    model=self.model
                )
            else:
                raise ValueError(f"Unknown provider: {self.provider}")

            logger.debug(f"Generated embedding: dimension={len(embedding)}, text_length={len(text)}")
            return embedding

        except Exception as e:
            logger.error(f"Failed to generate embedding: {e}")
            raise

    async def generate_embeddings_batch(self, texts: List[str]) -> List[List[float]]:
        """
        Generate embeddings for multiple texts in batch.

        More efficient than calling generate_embedding multiple times.
        FastEmbed handles batching automatically with excellent performance.

        Args:
            texts: List of texts to embed

        Returns:
            List of embedding vectors
        """
        try:
            # Preprocess all texts
            processed_texts = [self._preprocess_text(t) for t in texts]

            # Generate embeddings based on provider
            if self.provider == EmbeddingProvider.FASTEMBED:
                embeddings = await self._generate_fastembed_embeddings_batch(processed_texts)
            elif self.provider in [EmbeddingProvider.OPENAI, EmbeddingProvider.COHERE]:
                # Both OpenAI and Cohere are now unified in LLMService
                embeddings = await self.llm_service.generate_embeddings_batch(
                    texts=processed_texts,
                    model=self.model
                )
            else:
                raise ValueError(f"Unknown provider: {self.provider}")

            logger.info(f"Generated {len(embeddings)} embeddings in batch")
            return embeddings

        except Exception as e:
            logger.error(f"Failed to generate batch embeddings: {e}")
            raise

    def _preprocess_text(self, text: str) -> str:
        """
        Preprocess text before embedding.

        - Truncate to max length
        - Remove extra whitespace
        - Normalize unicode

        Args:
            text: Raw text

        Returns:
            Preprocessed text
        """
        import re
        import unicodedata

        if not text:
            return ""

        # Normalize unicode
        text = unicodedata.normalize("NFKC", text)

        # Remove extra whitespace
        text = re.sub(r"\s+", " ", text).strip()

        # Truncate to max length (depends on model)
        # FastEmbed models typically handle up to 512 tokens
        # Rough estimate: 1 token ~ 4 characters
        max_chars = {
            EmbeddingProvider.FASTEMBED: 8192,   # ~2048 tokens (safe margin)
            EmbeddingProvider.OPENAI: 32000,    # ~8k tokens
            EmbeddingProvider.COHERE: 20000
        }

        limit = max_chars.get(self.provider, 8192)
        if len(text) > limit:
            text = text[:limit]
            logger.debug(f"Truncated text to {limit} characters")

        return text

    # ========================================================================
    # FastEmbed Implementation (Default, Recommended)
    # ========================================================================

    @staticmethod
    def _load_fastembed_client(model: str):
        """Get-or-load the shared FastEmbed client for ``model``.

        Runs in a worker thread (the async embed methods dispatch it via
        asyncio.to_thread): the ONNX model init blocks for seconds and must
        never execute on the event loop.
        """
        with EmbeddingService._FASTEMBED_LOAD_LOCK:
            client = EmbeddingService._FASTEMBED_CLIENTS.get(model)
            if client is None:
                from fastembed import TextEmbedding

                logger.info(f"Loading FastEmbed model: {model}")
                if local_embedding_files_only():
                    client = TextEmbedding(model_name=model, local_files_only=True)
                else:
                    client = TextEmbedding(model_name=model)
                EmbeddingService._FASTEMBED_CLIENTS[model] = client
            return client

    async def _generate_fastembed_embedding(self, text: str) -> List[float]:
        """
        Generate embedding using FastEmbed (ONNX-based, local).

        FastEmbed advantages:
        - Written in Rust for performance
        - Uses ONNX Runtime (no PyTorch/TensorFlow needed)
        - ~10-20ms per embedding
        - ~100MB memory (vs 500MB+ for sentence-transformers)
        - Auto-caches models after first download

        Model load and ONNX inference are blocking sync calls, so both run
        in a worker thread — inline execution stalled the entire event loop
        (every concurrent request) for the model load on first use.
        """
        try:
            client = await asyncio.to_thread(
                self._load_fastembed_client, self.model
            )
            self._client = client  # legacy attribute — introspection reads it
            embeddings = await asyncio.to_thread(lambda: list(client.embed([text])))

            if not embeddings or len(embeddings) == 0:
                raise Exception("FastEmbed returned empty result")

            return embeddings[0].tolist()

        except ImportError:
            raise Exception(
                "FastEmbed package not installed. "
                "Run: pip install 'fastembed>=0.2.0'"
            )
        except Exception as e:
            logger.error(f"FastEmbed embedding generation failed: {e}")
            raise

    async def _generate_fastembed_embeddings_batch(self, texts: List[str]) -> List[List[float]]:
        """
        Generate embeddings using FastEmbed (batch).

        FastEmbed handles batching very efficiently with parallel processing.
        Runs in a worker thread — see _generate_fastembed_embedding.
        """
        try:
            client = await asyncio.to_thread(
                self._load_fastembed_client, self.model
            )
            embeddings = await asyncio.to_thread(lambda: list(client.embed(texts)))

            # Convert to list of lists
            return [emb.tolist() for emb in embeddings]

        except Exception as e:
            logger.error(f"FastEmbed batch embedding generation failed: {e}")
            raise

    # ========================================================================
    # FastEmbed Coarse Search for Hybrid Retrieval (NEW - Phase 4)
    # ========================================================================

    async def create_fastembed_embedding(self, text: str) -> "Optional[np.ndarray]":
        """
        Create 384-dimensional FastEmbed embedding for coarse search.

        Performance: <20ms per embedding
        Dimensions: 384 (BAAI/bge-small-en-v1.5)

        Args:
            text: Text to embed

        Returns:
            np.ndarray of 384 floats or None if failed
        """
        try:
            # Use existing _generate_fastembed_embedding method
            embedding_list = await self._generate_fastembed_embedding(text)

            # Convert to numpy array for consistency
            if NUMPY_AVAILABLE:
                embedding = np.array(embedding_list, dtype=np.float32)

                # Validate dimension (should be 384 for default model)
                if embedding.shape[0] != 384:
                    logger.warning(
                        f"FastEmbed embedding dimension is {embedding.shape[0]}, "
                        f"expected 384 for coarse search"
                    )

                return embedding
            else:
                # Fallback to list if numpy not available
                return embedding_list

        except Exception as e:
            logger.error(f"Failed to create FastEmbed embedding: {e}")
            return None

    async def cache_fastembed_embedding(
        self,
        episode_id: str,
        embedding: List[float],
        db: Optional[Any] = None
    ) -> bool:
        """
        Cache FastEmbed embedding in memory and optionally in LanceDB.

        Stores in LRU cache with 1000-episode limit.
        Also stores in LanceDB vector_fastembed column (384-dim).

        Args:
            episode_id: Episode ID
            embedding: 384-dimensional embedding vector
            db: Optional database session for LanceDB storage

        Returns:
            True if cached successfully
        """
        try:
            # Store in LRU cache (memory)
            self._lru_cache_put(episode_id, embedding)

            # Store in LanceDB if db session provided
            if db is not None:
                try:
                    from core.lancedb_handler import get_lancedb_handler
                    lancedb = get_lancedb_handler()

                    # Add to LanceDB with vector_fastembed column
                    success = await lancedb.add_embedding(
                        table_name="episodes",
                        episode_id=episode_id,
                        vector=embedding,
                        vector_column="vector_fastembed",  # Use 384-dim column
                        metadata={"source": "fastembed_coarse_search"}
                    )

                    if success:
                        logger.debug(f"Cached FastEmbed embedding in LanceDB for {episode_id}")

                except Exception as lancedb_err:
                    logger.warning(
                        f"Failed to cache in LanceDB (non-critical): {lancedb_err}"
                    )

            return True

        except Exception as e:
            logger.error(f"Failed to cache FastEmbed embedding: {e}")
            return False

    async def get_fastembed_embedding(
        self,
        episode_id: str,
        db: Optional[Any] = None
    ) -> Optional[List[float]]:
        """
        Get FastEmbed embedding from cache (LRU → LanceDB).

        Args:
            episode_id: Episode ID
            db: Optional database session for LanceDB fallback

        Returns:
            384-dimensional embedding or None if not found
        """
        try:
            # Check LRU cache first (fastest, ~1ms)
            cached = self._lru_cache_get(episode_id)
            if cached is not None:
                logger.debug(f"FastEmbed cache hit for {episode_id}")
                return cached

            # Fallback to LanceDB if db session provided
            if db is not None:
                try:
                    from core.lancedb_handler import get_lancedb_handler
                    lancedb = get_lancedb_handler()

                    # Retrieve from LanceDB
                    embedding = await lancedb.get_embedding(
                        table_name="episodes",
                        episode_id=episode_id,
                        vector_column="vector_fastembed"  # Use 384-dim column
                    )

                    if embedding is not None:
                        # Cache in LRU for future access
                        self._lru_cache_put(episode_id, embedding)
                        logger.debug(f"FastEmbed LanceDB lookup for {episode_id}")
                        return embedding

                except Exception as lancedb_err:
                    logger.warning(
                        f"Failed to retrieve from LanceDB: {lancedb_err}"
                    )

            return None

        except Exception as e:
            logger.error(f"Failed to get FastEmbed embedding: {e}")
            return None

    async def coarse_search_fastembed(
        self,
        agent_id: str,
        query: str,
        top_k: int = 100,
        db: Optional[Any] = None
    ) -> List[Tuple[str, float]]:
        """
        FastEmbed coarse search (retrieve top-k candidates).

        Performance: <20ms for top-100 candidates
        Returns: List of (episode_id, similarity_score)

        Args:
            agent_id: Agent ID to filter episodes
            query: Search query text
            top_k: Number of candidates to retrieve (default: 100)
            db: Optional database session

        Returns:
            List of tuples (episode_id, similarity_score)
        """
        try:
            # Create query embedding
            query_embedding = await self.create_fastembed_embedding(query)
            if query_embedding is None:
                logger.error("Failed to create query embedding for coarse search")
                return []

            # Search LanceDB using dual vector storage
            if db is not None:
                try:
                    from core.lancedb_handler import get_lancedb_handler
                    lancedb = get_lancedb_handler()

                    # Search using vector_fastembed column (384-dim)
                    results = await lancedb.similarity_search(
                        table_name="episodes",  # Assuming episodes table exists
                        vector=query_embedding,
                        vector_column="vector_fastembed",  # Use 384-dim FastEmbed column
                        top_k=top_k,
                        agent_id=agent_id
                    )

                    # Convert to list of tuples
                    return [
                        (r["episode_id"], r["score"])
                        for r in results
                    ]

                except Exception as lancedb_err:
                    logger.warning(
                        f"LanceDB coarse search failed: {lancedb_err}"
                    )

            return []

        except Exception as e:
            logger.error(f"FastEmbed coarse search failed: {e}")
            return []

    def _lru_cache_put(self, key: str, value: List[float]) -> None:
        """
        Put value in LRU cache with eviction policy.

        Args:
            key: Cache key (episode_id)
            value: 384-dimensional embedding vector
        """
        # If the key already exists, remove its prior occurrence from the
        # access-order list so re-caching an episode_id doesn't leave a stale
        # duplicate entry (which would corrupt eviction bookkeeping).
        if key in self._fastembed_cache_order:
            self._fastembed_cache_order.remove(key)

        # Evict oldest if at capacity
        if len(self._fastembed_cache_order) >= self._fastembed_cache_max:
            oldest_key = self._fastembed_cache_order.pop(0)
            if oldest_key in self._fastembed_cache:
                del self._fastembed_cache[oldest_key]
                logger.debug(f"Evicted {oldest_key} from FastEmbed cache")

        # Add new entry
        self._fastembed_cache[key] = value
        self._fastembed_cache_order.append(key)

    def _lru_cache_get(self, key: str) -> Optional[List[float]]:
        """
        Get value from LRU cache and update access order.

        Args:
            key: Cache key (episode_id)

        Returns:
            Cached embedding or None if not found
        """
        if key in self._fastembed_cache:
            # Update access order (move to end)
            self._fastembed_cache_order.remove(key)
            self._fastembed_cache_order.append(key)
            return self._fastembed_cache[key]
        return None

    def get_cache_stats(self) -> Dict[str, Any]:
        """
        Get FastEmbed LRU cache statistics.

        Returns:
            Dictionary with cache size, max size, hit rate metrics
        """
        return {
            "current_size": len(self._fastembed_cache),
            "max_size": self._fastembed_cache_max,
            "utilization_percent": len(self._fastembed_cache) / self._fastembed_cache_max * 100,
            "keys_cached": len(self._fastembed_cache_order)
        }

    # ========================================================================
    # Cross-Encoder Reranking for Hybrid Retrieval (NEW - Phase 4 Plan 02)
    # ========================================================================

    async def rerank_cross_encoder(
        self,
        query: str,
        episode_ids: List[str],
        agent_id: str,
        db: Session
    ) -> List[Tuple[str, float]]:
        """
        Rerank episodes using cross-encoder.

        Performance: <150ms for 50 candidates
        Returns: List of (episode_id, reranked_score)

        Args:
            query: Search query text
            episode_ids: List of episode IDs to rerank
            agent_id: Agent ID for filtering
            db: Database session

        Returns:
            List of (episode_id, normalized_score) sorted by relevance (descending)
        """
        from core.models import AgentEpisode

        # Lazy load cross-encoder
        if not hasattr(self, '_cross_encoder'):
            try:
                from sentence_transformers import CrossEncoder
                self._cross_encoder = CrossEncoder(
                    "BAAI/bge-large-en-v1.5",
                    device="cpu"
                )
                logger.info("Cross-encoder loaded for reranking")
            except ImportError:
                logger.warning("sentence_transformers not available, reranking disabled")
                return []
            except Exception as e:
                logger.error(f"Failed to load cross-encoder: {e}")
                return []

        # Fetch episode content
        episodes = db.query(AgentEpisode).filter(
            AgentEpisode.id.in_(episode_ids),
            AgentEpisode.agent_id == agent_id
        ).all()

        episode_map = {ep.id: ep for ep in episodes}

        # Create (query, episode_text) pairs
        pairs = [
            (query, episode_map[ep_id].task_description or "")
            for ep_id in episode_ids
            if ep_id in episode_map
        ]

        if not pairs:
            logger.warning("No valid episode content for reranking")
            return []

        # Rerank
        try:
            scores = self._cross_encoder.predict(pairs)
        except Exception as e:
            logger.error(f"Cross-encoder prediction failed: {e}")
            return []

        # Normalize to [0, 1]
        if NUMPY_AVAILABLE:
            scores_array = np.array(scores)
            normalized_scores = (scores_array - scores_array.min()) / (scores_array.max() - scores_array.min() + 1e-8)
            scores = normalized_scores.tolist()
        else:
            # Python fallback
            min_score = min(scores)
            max_score = max(scores)
            score_range = max_score - min_score + 1e-8
            scores = [(s - min_score) / score_range for s in scores]

        # Return sorted
        results = list(zip(episode_ids, scores))
        results.sort(key=lambda x: x[1], reverse=True)
        return results

    # Cloud implementations (OpenAI, Cohere) are now consolidated in LLMService.
    # We no longer need local _generate_openai_embedding or _generate_cohere_embedding blocks here.


# Redundant LanceDBHandler class removed. 
# Use core.lancedb_handler.get_lancedb_handler() instead.


# ============================================================================
# Convenience Functions
# ============================================================================

async def generate_embedding(
    text: str,
    provider: Optional[str] = None,
    workspace_id: Optional[str] = None,
    tenant_id: Optional[str] = None
) -> List[float]:
    """
    Convenience function to generate a single embedding.

    Args:
        text: Text to embed
        provider: Optional provider override (default: fastembed)
        workspace_id: Workspace ID
        tenant_id: Legacy alias for workspace_id

    Returns:
        Embedding vector
    """
    service = EmbeddingService(provider=provider, workspace_id=workspace_id, tenant_id=tenant_id)
    return await service.generate_embedding(text)


async def generate_embeddings_batch(
    texts: List[str],
    provider: Optional[str] = None,
    workspace_id: Optional[str] = None,
    tenant_id: Optional[str] = None
) -> List[List[float]]:
    """
    Convenience function to generate batch embeddings.

    Args:
        texts: List of texts to embed
        provider: Optional provider override (default: fastembed)
        workspace_id: Workspace ID
        tenant_id: Legacy alias for workspace_id

    Returns:
        List of embedding vectors
    """
    service = EmbeddingService(provider=provider, workspace_id=workspace_id, tenant_id=tenant_id)
    return await service.generate_embeddings_batch(texts)
