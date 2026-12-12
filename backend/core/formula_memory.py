"""
Formula Memory Manager for ATOM Platform
Provides hybrid SQL (Strict) + LanceDB (Semantic) storage for formulas.
Enables high-fidelity "Teacher Cards" for Agent Learning and Strict Code for Execution.
"""

from datetime import datetime
import json
import logging
from typing import Any, Dict, List, Optional
import uuid
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Table name for formula cards in LanceDB
FORMULA_CARDS_TABLE = "formula_cards"

class FormulaMemoryManager:
    """
    Manages formula storage and retrieval using a hybrid approach:
    - Postgres: Exact definitions, code, and parameters (Execution Engine).
    - LanceDB: "Rich Formula Cards" (Markdown) for Semantic Search and Agent Learning.
    - GraphRAG: Optional dependency edges for lineage tracing (Stakeholder View).
    """

    def __init__(self, workspace_id: str = "default"):
        self.workspace_id = workspace_id
        self._lancedb = None
        self._initialized = False

    def _ensure_initialized(self):
        """Lazy initialization of LanceDB."""
        if self._initialized:
            return

        try:
            from core.lancedb_handler import get_lancedb_handler
            self._lancedb = get_lancedb_handler(self.workspace_id)
            self._ensure_formulas_table()
        except Exception as e:
            logger.warning(f"LanceDB not available for formulas: {e}")
            self._lancedb = None

        self._initialized = True

    def _ensure_formulas_table(self):
        """Create formulas table if it doesn't exist."""
        if self._lancedb is None:
            return

        try:
            table = self._lancedb.get_table(FORMULA_CARDS_TABLE)
            if table is None:
                self._lancedb.create_table(FORMULA_CARDS_TABLE)
                logger.info(f"Created '{FORMULA_CARDS_TABLE}' table in LanceDB")
        except Exception as e:
            logger.error(f"Failed to create formulas table: {e}")

    def add_formula(
        self,
        expression: str,
        name: str,
        domain: str = "general",
        use_case: str = "",
        parameters: List[Dict[str, str]] = None,
        example_input: Dict[str, Any] = None,
        example_output: Any = None,
        source: str = "user_taught",
        user_id: str = "default_user",
        dependencies: List[str] = None
    ) -> Optional[str]:
        """
        Add a formula to Hybrid Memory (Postgres + LanceDB).
        """
        self._ensure_initialized()
        from core.models import Formula

        from core.database import get_db_session

        if parameters is None:
            parameters = []
        if dependencies is None:
            dependencies = []

        # 1. Save Strict Definition to Postgres
        formula_id = str(uuid.uuid4())
        
        try:
            with get_db_session() as db:
                formula = Formula(
                    id=formula_id,
                    name=name,
                    expression=expression,
                    description=use_case,
                    domain=domain,
                    parameters=parameters,
                    dependencies=dependencies,
                    creator_id=user_id
                )
                db.add(formula)
                db.commit()
                db.refresh(formula)
                db.close()
            logger.info(f"Formula SQL saved: {name} ({formula_id})")
        except Exception as e:
            logger.error(f"Failed to save formula to SQL: {e}")
            return None

        # 2. Determine Dependency Names for Rich Card
        # We want the card to say "Requires: Net Revenue" not "Requires: f123"
        dep_names = []
        if dependencies:
            try:
                with get_db_session() as db:
                    deps = db.query(Formula).filter(Formula.id.in_(dependencies)).all()
                    dep_names = [d.name for d in deps]
                    db.close()
            except Exception as e:
                logger.debug(f"Could not fetch dependency names: {e}")

        # 3. Create "Rich Formula Card" (Markdown)
        # This is optimized for Agent Reading/Learning
        markdown_card = f"""# Formula: {name}
        
## The Math
`{expression}`

## When to use
{use_case}
Domain: {domain}

## Parameters
{json.dumps(parameters, indent=2)}

## Dependencies
{chr(10).join([f'- Requires: {d}' for d in dep_names]) if dep_names else '(None)'}

## Example
Input: {json.dumps(example_input)}
Output: {json.dumps(example_output)}
"""
        
        # 4. Save Rich Card to LanceDB (Vector Memory)
        if self._lancedb:
            try:
                metadata = {
                    "formula_id": formula_id,
                    "name": name,
                    "domain": domain,
                    "type": "formula_card",
                    "source": source
                }
                
                self._lancedb.add_document(
                    table_name=FORMULA_CARDS_TABLE,
                    text=markdown_card, # Agent reads this entire card
                    source=f"formula:{source}",
                    metadata=metadata,
                    user_id=user_id,
                )
                logger.info(f"Formula Card embedded in LanceDB: {name}")
                
            except Exception as e:
                logger.error(f"Failed to embed formula card: {e}")
                # We don't fail the whole op if vector fails, SQL is safe
                
        return formula_id

    def search_formulas(
        self,
        query: str,
        domain: Optional[str] = None,
        limit: int = 5,
        user_id: Optional[str] = None,
        include_definition: bool = False
    ) -> List[Dict[str, Any]]:
        """Search for formulas. Returns the Rich Markdown Cards."""
        import math
        self._ensure_initialized()
        if not self._lancedb:
            logger.warning("Cannot search formulas: LanceDB not available")
            return []
        try:
            filters = [f"metadata LIKE '%\"domain\": \"{domain}\"%'"] if domain else []
            filter_str = " AND ".join(filters) if filters else None
            results = self._lancedb.search(
                table_name=FORMULA_CARDS_TABLE, query=query, user_id=user_id,
                limit=limit, filter_str=filter_str
            )
            cards = []
            for result in results:
                try:
                    md = result.get("metadata", "{}")
                    md = json.loads(md) if isinstance(md, str) else md
                    fid = md.get("formula_id") if isinstance(md, dict) else None
                    if not isinstance(fid, str) or not fid.strip():
                        continue
                    raw = result.get("score") if result.get("score") is not None else 1.0 - result.get("_distance", 0.0)
                    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
                        continue
                    cards.append({"id": fid, "name": md.get("name", ""), "content": result.get("text", ""),
                                  "score": min(1.0, max(0.0, float(raw)))})
                except (TypeError, ValueError, AttributeError, json.JSONDecodeError):
                    continue
            if include_definition and cards:
                from core.models import Formula
                from core.database import get_db_session
                with get_db_session() as db:
                    rows = db.query(Formula).filter(Formula.id.in_([c["id"] for c in cards])).all()
                    by_id = {
                        f.id: {
                            "name": f.name,
                            "expression": f.expression,
                            "domain": f.domain,
                            "parameters": f.parameters,
                            "use_case": f.description,
                            "creator_id": f.creator_id,
                            "tenant_id": f.tenant_id,
                        }
                        for f in rows
                    }
                kept = []
                for card in cards:
                    f = by_id.get(card["id"])
                    if f is None:
                        continue
                    if domain is not None and f["domain"] != domain:
                        continue
                    if user_id is not None and f["creator_id"] != user_id:
                        continue
                    if f["tenant_id"] is not None and f["tenant_id"] != getattr(self, "workspace_id", None):
                        continue
                    card.pop("content", None)
                    card.update(name=f["name"], expression=f["expression"], domain=f["domain"],
                                parameters=f["parameters"], use_case=f["use_case"])
                    kept.append(card)
                cards = kept
            return cards
        except Exception as e:
            logger.error(f"Formula search failed: {e}")
            return []

    def get_formula(self, formula_id: str) -> Optional[Dict[str, Any]]:
        """Get strict formula definition from Postgres (Source of Truth)."""
        from core.models import Formula

        from core.database import get_db_session
        
        try:
            with get_db_session() as db:
                formula = db.query(Formula).filter(Formula.id == formula_id).first()
                if not formula:
                    db.close()
                    return None
                
                result = {
                    "id": formula.id,
                    "name": formula.name,
                    "expression": formula.expression,
                    "domain": formula.domain,
                    "parameters": formula.parameters,
                    "dependencies": formula.dependencies
                }
                db.close()
            return result
        except Exception as e:
            logger.error(f"Failed to get formula SQL: {e}")
            return None

    def apply_formula(
        self,
        formula_id: str,
        inputs: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Execute a formula using strict SQL definition.
        """
        formula = self.get_formula(formula_id)

        if not formula:
            return {"success": False, "error": f"Formula {formula_id} not found"}

        expression = formula.get("expression", "")

        # CODE INJECTION FIX: Use safe_eval_with_math with AST validation
        # This prevents sandbox escape via __class__, __base__, __subclasses__, etc.
        from core.safe_evaluator import safe_eval_with_math, SafeEvalError

        try:
            # Safe evaluation with AST validation and math functions
            result = safe_eval_with_math(expression, inputs)
            return {
                "success": True,
                "result": result,
                "formula_name": formula.get("name")
            }
        except SafeEvalError as e:
            logger.error(f"Code injection blocked in formula '{formula_id}': {e}")
            return {"success": False, "error": f"Unsafe expression: {str(e)}"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_formula(self, formula_id: str) -> bool:
        """Delete from Postgres AND LanceDB."""
        self._ensure_initialized()
        from core.models import Formula

        from core.database import get_db_session
        
        success = False
        # 1. SQL Delete
        try:
            with get_db_session() as db:
                row = db.query(Formula).filter(Formula.id == formula_id).first()
                if row:
                    db.delete(row)
                    db.commit()
                    success = True
                db.close()
        except Exception as e:
            logger.error(f"SQL Delete failed: {e}")
            
        # 2. LanceDB Delete
        # Previously this branch was a literal `pass` with a TODO, so the rich
        # formula card stayed in vector memory and search_formulas kept
        # returning a card for a formula_id that no longer exists in Postgres
        # (stale-data leak). metadata is stored as a JSON string, so filter via
        # a LIKE clause on the embedded formula_id (mirrors the search filter).
        if self._lancedb:
            try:
                safe_id = formula_id.replace("'", "''")
                filter_expr = f"metadata LIKE '%\"formula_id\": \"{safe_id}\"%'"
                # Route through the handler's locked delete: a concurrent
                # re-embed migration replaces the whole table with one commit,
                # and an unlocked delete would be overwritten by it (card
                # resurrected) or delete from the replaced version.
                delete_rows = getattr(self._lancedb, "delete_rows_by_filter", None)
                if delete_rows is not None:
                    delete_rows(FORMULA_CARDS_TABLE, filter_expr)
                else:
                    table = self._lancedb.get_table(FORMULA_CARDS_TABLE)
                    if table is not None:
                        table.delete(filter_expr)
            except Exception as e:
                logger.warning(f"LanceDB delete for formula {formula_id} failed (best-effort): {e}")
        return success

_formula_manager: Optional[FormulaMemoryManager] = None

def get_formula_manager(workspace_id: str = "default") -> FormulaMemoryManager:
    global _formula_manager
    if _formula_manager is None or _formula_manager.workspace_id != workspace_id:
        _formula_manager = FormulaMemoryManager(workspace_id)
    return _formula_manager
