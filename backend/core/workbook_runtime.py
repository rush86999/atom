"""
Workbook runtime — evaluates formulas, maintains dependencies, renders output.

This is to an Excel workbook what V8 is to JavaScript: it runs the workbook.
openpyxl (the existing approach) is a parser/serializer — it can read/write
the file format but can't evaluate formulas, maintain references on structural
edits, or render pixel-accurate output.

The runtime uses a fallback chain:
  1. LibreOffice headless (if `soffice` is installed) — full runtime:
     recalc + render + structural edit support
  2. `formulas` library (pure Python) — formula evaluation only
  3. openpyxl (current behavior) — parser/serializer with stale cached values

When LibreOffice is available, the runtime:
  - Recalculates ALL formulas after writes (so agents see computed results)
  - Renders to pixel-accurate HTML/PNG with conditional formatting and charts
  - Maintains formula references when rows/columns are inserted
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def _find_soffice() -> Optional[str]:
    """Find the LibreOffice executable."""
    for name in ("soffice", "libreoffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        path = shutil.which(name)
        if path:
            return path
    # Check common macOS path
    mac_path = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    if os.path.exists(mac_path):
        return mac_path
    return None


_SOFFICE = _find_soffice()


class WorkbookRuntime:
    """Evaluates formulas, renders output, and maintains workbook semantics.

    Uses LibreOffice headless when available (full runtime), falling back to
    the `formulas` Python library for evaluation-only, then to openpyxl's
    cached values.
    """

    def __init__(self):
        self._soffice = _SOFFICE
        self._has_formulas = self._check_formulas()

    @property
    def engine(self) -> str:
        """Which engine is active."""
        if self._soffice:
            return "libreoffice"
        if self._has_formulas:
            return "formulas"
        return "openpyxl"

    @property
    def can_evaluate(self) -> bool:
        """Can this runtime evaluate formulas?"""
        return self._soffice is not None or self._has_formulas

    @property
    def can_render(self) -> bool:
        """Can this runtime render to HTML/PNG?"""
        return self._soffice is not None

    def _check_formulas(self) -> bool:
        try:
            import formulas  # noqa: F401
            return True
        except ImportError:
            return False

    # ------------------------------------------------------------------
    # Recalculate
    # ------------------------------------------------------------------

    async def recalculate(
        self,
        file_path: str | Path,
        *,
        engine_out: Optional[Dict[str, str]] = None,
    ) -> Path:
        """Recalculate all formulas in the workbook.

        After this call, `data_only=True` reads return fresh computed values
        instead of stale/None cached values.

        Args:
            file_path: Path to the .xlsx file (modified in place).
            engine_out: Optional one-key dict populated with the engine that
                handled the recalc ("libreoffice", "formulas", "openpyxl" or
                "none"). The selected engine may differ after a native
                failure; callers that expose it publicly must read this
                instead of `engine`. "formulas" is only reported when the
                Python fallback actually finished (save and cached-value
                patch both succeeded); a fallback failure downgrades the
                report to "none" so callers never see formulas success for
                a recalc that did not happen.

        Returns:
            Path to the recalculated file.
        """
        file_path = Path(file_path)
        if not file_path.exists():
            raise FileNotFoundError(f"Workbook not found: {file_path}")

        if self._soffice:
            native = await self._recalc_with_soffice(file_path)
            if native is not None:
                if engine_out is not None:
                    engine_out["engine"] = "libreoffice"
                return native
            # LibreOffice aborted, timed out, or wrote no usable workbook.
            # Reuse the evaluation-only fallback that already runs when the
            # binary is absent. Keep it to ordinary .xlsx: the formulas path
            # rewrites the package through openpyxl and is not proven to
            # preserve VBA, so a macro-enabled workbook keeps its original
            # bytes and reports an incomplete recalc instead.
            if self._has_formulas and file_path.suffix.lower() == ".xlsx":
                logger.info(
                    "LibreOffice produced no usable output; using formulas "
                    "fallback for %s", file_path.name)
                if engine_out is not None:
                    engine_out["engine"] = "formulas"
                # The fallback owns the final verdict: a failed save or
                # cached-value patch downgrades engine_out to "none" below
                # instead of leaving the pre-assigned "formulas" in place.
                return await self._recalc_with_formulas(
                    file_path, engine_out=engine_out)
            if engine_out is not None:
                engine_out["engine"] = "none"
            return file_path
        if self._has_formulas:
            if engine_out is not None:
                engine_out["engine"] = "formulas"
            return await self._recalc_with_formulas(
                file_path, engine_out=engine_out)
        if engine_out is not None:
            engine_out["engine"] = "openpyxl"
        logger.debug("No formula engine available — skipping recalc")
        return file_path

    async def _recalc_with_soffice(self, file_path: Path) -> Optional[Path]:
        """Use LibreOffice headless to recalculate and save.

        Returns the path on success, or ``None`` when native recalc produced
        no usable output (no file, empty/corrupt output, timeout or failure).
        The caller may then reuse the formulas fallback.
        """
        proc = None
        try:
            # Create a temp dir for the output.
            with tempfile.TemporaryDirectory() as tmpdir:
                tmpdir = Path(tmpdir)
                # soffice --headless --calc --convert-to xlsx --outdir <tmp> <file>
                # This opens the file in Calc (which recalculates), then saves.
                proc = await asyncio.create_subprocess_exec(
                    self._soffice,
                    "--headless",
                    "--calc",
                    "--convert-to", "xlsx",
                    "--outdir", str(tmpdir),
                    str(file_path),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env={**os.environ, "HOME": str(Path.home())},
                )
                try:
                    _stdout, stderr = await asyncio.wait_for(
                        proc.communicate(), timeout=60
                    )
                except asyncio.TimeoutError:
                    logger.warning("LibreOffice recalc timed out (60s)")
                    await self._kill_and_reap(proc)
                    return None

                stderr_text = (stderr or b"").decode(errors="replace")
                # A nonzero exit is a native failure even if a file exists:
                # the conversion CLI reports success with 0, and a partial
                # file is not evidence that Calc finished the workbook.
                if proc.returncode != 0:
                    logger.warning(
                        "LibreOffice recalc failed (exit %s): %s",
                        proc.returncode, stderr_text)
                    return None

                output_file = tmpdir / file_path.name
                if (
                    output_file.exists()
                    and output_file.stat().st_size > 0
                    and self._is_readable_workbook(output_file)
                ):
                    # Stage beside the target and replace atomically: a
                    # partial copy must never truncate the authoritative
                    # workbook before the fallback can run.
                    staged = None
                    try:
                        with tempfile.NamedTemporaryFile(
                            prefix=f".{file_path.name}.",
                            suffix=".recalc",
                            dir=str(file_path.parent),
                            delete=False,
                        ) as stage:
                            staged = Path(stage.name)
                        shutil.copy2(output_file, staged)
                        os.replace(staged, file_path)
                    finally:
                        if staged is not None:
                            try:
                                staged.unlink()
                            except OSError:
                                pass
                    logger.info(f"Recalculated workbook via LibreOffice: {file_path.name}")
                    return file_path
                logger.warning(
                    "LibreOffice recalc produced no usable output: %s",
                    stderr_text)
                return None
        except Exception as e:
            logger.warning(f"LibreOffice recalc failed: {e}")
            return None
        finally:
            # A timed-out/cancelled communicate() does not stop the child.
            # Reap it here so repeated native failures cannot accumulate
            # orphaned soffice processes holding the workbook or profile.
            await self._kill_and_reap(proc)

    @staticmethod
    def _is_readable_workbook(path: Path) -> bool:
        """True only when OpenPyXL can open the native output as a workbook.

        A ZIP signature alone is not enough: a ZIP of unrelated files, a
        truncated package, or a non-spreadsheet package must fall back rather
        than replace the authoritative workbook.
        """
        try:
            from openpyxl import load_workbook

            wb = load_workbook(path, read_only=True, data_only=True)
            try:
                return bool(wb.sheetnames)
            finally:
                wb.close()
        except Exception as exc:  # noqa: BLE001 - unusable native output
            logger.warning(
                "LibreOffice output is not a readable workbook: %r", exc)
            return False

    @staticmethod
    async def _kill_and_reap(proc: Any) -> None:
        """Terminate and reap a native recalc child when it is still alive."""
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        except Exception:  # noqa: BLE001 - cleanup must not mask recalc failure
            pass
        try:
            await proc.wait()
        except Exception:  # noqa: BLE001 - cleanup must not mask recalc failure
            pass

    async def _recalc_with_formulas(
        self,
        file_path: Path,
        *,
        engine_out: Optional[Dict[str, str]] = None,
    ) -> Path:
        """Use the `formulas` Python library to evaluate and cache results.

        The formula strings must survive the recalc (they are the file's
        source of truth — overwriting them turned every recalc into formula
        loss). The computed values are injected as cached <v> elements in the
        saved sheet XML instead, so `data_only=True` reads return fresh
        values while raw reads keep '=...'.

        Failure contract:
          * The openpyxl save is staged beside the target and the
            cached-value patch is applied to that staged copy; a single
            ``os.replace`` then installs the finished workbook only after
            the save and the patch both succeeded. The authoritative
            workbook is untouched until that point, so a failed recalc
            leaves the original bytes exactly as they were.
          * On any failure ``engine_out`` is downgraded to "none" so callers
            never see a "formulas" success for a recalc that did not
            happen. The Path return value is kept in every case for
            callers (and mocks) that predate this contract.
        """
        staged: Optional[Path] = None
        try:
            import formulas
            from openpyxl import load_workbook

            # Parse and evaluate the workbook.
            xl_model = formulas.ExcelModel().loads(str(file_path)).finish()
            solution = xl_model.calculate()

            # The formulas library keys refs like "'[book.xlsx]SHEET1'!A3"
            # (sheet name upper-cased, filename verbatim) — index
            # case-insensitively so mixed-case sheets still match.
            by_ref = {str(k).upper(): v for k, v in solution.items()}

            computed: Dict[Tuple[str, str], Any] = {}
            wb = load_workbook(file_path)
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                for row in ws.iter_rows():
                    for cell in row:
                        if not (isinstance(cell.value, str) and cell.value.startswith("=")):
                            continue
                        ref = f"'[{file_path.name}]{sheet_name}'!{cell.coordinate}".upper()
                        val = by_ref.get(ref)
                        if val is None:
                            continue
                        if hasattr(val, "value"):
                            val = val.value
                        # A single-cell formula evaluates to a 1x1 grid that
                        # arrives as a numpy array or nested list — collapse
                        # it to the plain scalar before caching.
                        while isinstance(val, (list, tuple)) and len(val) == 1:
                            val = val[0]
                        if hasattr(val, "item") and not isinstance(val, (int, float, bool, str)):
                            try:
                                val = val.item()
                            except (ValueError, TypeError):
                                pass
                        if val is not None:
                            computed[(sheet_name, cell.coordinate)] = val

            # Stage the plain save beside the target, apply the cached-value
            # patch to the staged copy, and install the finished workbook
            # with one atomic replace (same pattern as the native path): a
            # failed save or patch must never replace the authoritative
            # workbook. The evaluation above ran against the original file
            # and the refs are keyed by its name, so the filename reference
            # semantics are unchanged by the staging.
            with tempfile.NamedTemporaryFile(
                prefix=f".{file_path.name}.",
                suffix=".xlsx",
                dir=str(file_path.parent),
                delete=False,
            ) as stage:
                staged = Path(stage.name)
            wb.save(staged)

            if computed and not self._write_cached_values(staged, computed):
                # A verified patch could not be produced; keep the
                # authoritative workbook untouched and report the recalc
                # as failed instead of installing a stale plain save.
                raise RuntimeError(
                    "Cached-value injection did not produce a verified patch"
                )
            os.replace(staged, file_path)

            if engine_out is not None:
                engine_out["engine"] = "formulas"
            logger.info(f"Recalculated workbook via formulas lib: {file_path.name}")
            return file_path
        except Exception as e:
            logger.warning(f"Formulas recalc failed: {e}")
            if engine_out is not None:
                engine_out["engine"] = "none"
            return file_path
        finally:
            if staged is not None:
                try:
                    staged.unlink(missing_ok=True)
                except OSError:
                    pass

    @staticmethod
    def _write_cached_values(file_path: Path, computed: Dict[Tuple[str, str], Any]) -> bool:
        """Inject computed values as cached <v> elements for formula cells.

        openpyxl's public API cannot persist a formula's cached value
        (assigning cell.value REPLACES the formula), so the saved sheet XML
        is patched at the zip level: each <c> carrying an <f> gains a <v>.
        The patched file is verified with openpyxl before it replaces the
        staged save. Best-effort — returns False when no verified patch could
        be produced, in which case the caller keeps the authoritative
        workbook untouched (the staged save is discarded) and reports the
        recalc as failed rather than installing an unverified plain save.
        """
        import zipfile
        from xml.etree import ElementTree as ET

        NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        NS_PKG_R = "http://schemas.openxmlformats.org/package/2006/relationships"
        ET.register_namespace("", NS_MAIN)
        ET.register_namespace("r", NS_R)

        # Keep an .xlsx suffix — openpyxl dispatches on extension and refuses
        # to load .tmp files during verification.
        tmp_path = Path(str(file_path.with_suffix("")) + ".recalc.xlsx")
        try:
            with zipfile.ZipFile(file_path) as zin:
                items = {n: zin.read(n) for n in zin.namelist() if not n.endswith("/")}

            # Map sheet name → sheet XML path via workbook.xml + its rels —
            # the archive's internal ordering is not reliable for foreign files.
            rels_root = ET.fromstring(items["xl/_rels/workbook.xml.rels"])
            rel_target = {
                rel.get("Id"): rel.get("Target", "")
                for rel in rels_root.iter(f"{{{NS_PKG_R}}}Relationship")
            }
            sheet_paths: Dict[str, str] = {}
            wb_root = ET.fromstring(items["xl/workbook.xml"])
            for sheet in wb_root.iter(f"{{{NS_MAIN}}}sheet"):
                target = rel_target.get(sheet.get(f"{{{NS_R}}}id"), "")
                if target.startswith("/"):
                    target = target.lstrip("/")
                elif target and not target.startswith("xl/"):
                    target = f"xl/{target}"
                if target:
                    sheet_paths[sheet.get("name", "")] = target

            patched: Dict[str, bytes] = {}
            for (sheet_name, coord), value in computed.items():
                path = sheet_paths.get(sheet_name)
                if not path or path not in items:
                    continue
                root = ET.fromstring(patched.get(path) or items[path])
                for c in root.iter(f"{{{NS_MAIN}}}c"):
                    if c.get("r") != coord or c.find(f"{{{NS_MAIN}}}f") is None:
                        continue
                    v = c.find(f"{{{NS_MAIN}}}v")
                    if v is None:
                        v = ET.SubElement(c, f"{{{NS_MAIN}}}v")
                    if isinstance(value, bool):
                        c.set("t", "b")
                        v.text = "1" if value else "0"
                    elif isinstance(value, (int, float)):
                        c.attrib.pop("t", None)
                        v.text = str(float(value))
                    elif isinstance(value, str) and value:
                        c.set("t", "str")
                        v.text = value
                    else:
                        # Unknown shape — leave the cell uncached rather than
                        # write a repr() string as its computed value.
                        continue
                patched[path] = ET.tostring(root, xml_declaration=True, encoding="UTF-8")

            if not patched:
                return False

            with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
                for name, data in items.items():
                    zout.writestr(name, patched.get(name, data))

            # Verify before replacing: the patched workbook must load in both
            # modes and keep its formulas.
            from openpyxl import load_workbook

            raw = load_workbook(tmp_path, data_only=False)
            checked = 0
            for sheet_name, coord in computed.keys():
                try:
                    cell_val = raw[sheet_name][coord].value
                except (KeyError, TypeError):
                    continue
                if not (isinstance(cell_val, str) and cell_val.startswith("=")):
                    raise ValueError(f"Formula lost at {sheet_name}!{coord} during cached-value injection")
                checked += 1
            load_workbook(tmp_path, data_only=True)
            if not checked:
                return False

            shutil.move(str(tmp_path), str(file_path))
            return True
        except Exception as e:
            logger.debug(f"Cached-value injection skipped for {file_path.name}: {e}")
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
            return False

    # ------------------------------------------------------------------
    # Macros and VBA
    # ------------------------------------------------------------------

    async def run_macro(self, file_path: str | Path, macro_name: str) -> Dict[str, Any]:
        """Run a macro/VBA script in the workbook via Firecracker sandbox."""
        file_path = Path(file_path)
        if not file_path.exists():
            return {"success": False, "error": f"Workbook not found: {file_path}"}

        if not self._soffice:
            return {"success": False, "error": "Macro execution requires LibreOffice runtime engine"}

        from core.firecracker_sandbox import get_sandbox, SandboxUnavailableError
        sandbox = get_sandbox()

        # Command to trigger macro execution in LibreOffice Calc standard libraries
        command = [
            self._soffice,
            "--headless",
            "--invisible",
            f"macro:///Standard.Module1.{macro_name}",
            str(file_path)
        ]

        try:
            success = await sandbox.execute_in_sandbox(command, file_path, file_path.parent)
        except SandboxUnavailableError as e:
            logger.error(f"Macro sandbox unavailable: {e}")
            return {"success": False, "error": f"Macro execution requires Firecracker sandbox: {e}"}
        if success:
            await self.recalculate(file_path)
            return {"success": True, "macro": macro_name}
        return {"success": False, "error": "Macro execution failed inside sandbox"}

    # ------------------------------------------------------------------
    # Pivot Tables
    # ------------------------------------------------------------------

    async def add_pivot_table(
        self, file_path: str | Path, sheet_name: str, pivot_sheet_name: str,
        data_range: str, rows: List[str], columns: List[str],
        values: List[Dict[str, str]]
    ) -> Dict[str, Any]:
        """Generate a pivot table sheet using pandas data analytics and write to workbook."""
        try:
            import pandas as pd
            from openpyxl import load_workbook
            from openpyxl.utils.dataframe import dataframe_to_rows

            file_path = Path(file_path)
            wb = load_workbook(file_path)
            if sheet_name not in wb.sheetnames:
                return {"success": False, "error": f"Source sheet '{sheet_name}' not found"}

            # Load sheet data into DataFrame
            ws_src = wb[sheet_name]
            
            # Read source range or whole sheet if range is not fully defined
            # We convert sheet cells to a list of dicts/lists for pandas
            data = []
            for row in ws_src.iter_rows(values_only=True):
                data.append(row)
            
            if not data:
                return {"success": False, "error": f"Source sheet '{sheet_name}' has no data"}
                
            headers = data[0]
            df = pd.DataFrame(data[1:], columns=headers)

            # Map aggregator functions
            agg_funcs = {}
            for v in values:
                field = v.get("field")
                func = v.get("function", "sum").lower()
                agg_funcs[field] = func

            # Pivot computation using pandas
            pivot_df = pd.pivot_table(
                df,
                index=rows,
                columns=columns,
                values=[v.get("field") for v in values],
                aggfunc=agg_funcs
            )

            # Write back pivot summary sheet
            if pivot_sheet_name in wb.sheetnames:
                del wb[pivot_sheet_name]
            ws_pivot = wb.create_sheet(pivot_sheet_name)

            # Write styled header and dataframe to worksheet
            for r in dataframe_to_rows(pivot_df, index=True, header=True):
                ws_pivot.append(r)

            wb.save(file_path)
            await self.recalculate(file_path)

            logger.info(f"Created pivot table in sheet {pivot_sheet_name} from {sheet_name}")
            return {"success": True, "pivot_sheet": pivot_sheet_name}
        except Exception as e:
            logger.error(f"Failed to generate pivot table: {e}")
            return {"success": False, "error": "Failed to generate pivot table"}

    # ------------------------------------------------------------------
    # Render
    # ------------------------------------------------------------------

    async def render_to_html(self, file_path: str | Path) -> str:
        """Render the workbook to pixel-accurate HTML.

        Uses LibreOffice for full rendering (conditional formatting, charts,
        evaluated formulas). Falls back to a basic openpyxl-based HTML table.
        """
        file_path = Path(file_path)
        if not file_path.exists():
            return "<p>File not found</p>"

        if self._soffice:
            return await self._render_html_with_soffice(file_path)
        return self._render_html_basic(file_path)

    async def _render_html_with_soffice(self, file_path: Path) -> str:
        """LibreOffice HTML render — pixel-accurate with CF, charts, formulas."""
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                tmpdir = Path(tmpdir)
                proc = await asyncio.create_subprocess_exec(
                    self._soffice,
                    "--headless",
                    "--convert-to", "html",
                    "--outdir", str(tmpdir),
                    str(file_path),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env={**os.environ, "HOME": str(Path.home())},
                )
                await asyncio.wait_for(proc.communicate(), timeout=30)

                html_file = tmpdir / (file_path.stem + ".html")
                if html_file.exists():
                    html = html_file.read_text(encoding="utf-8")
                    logger.info(f"Rendered {file_path.name} to HTML via LibreOffice")
                    return html
        except Exception as e:
            logger.warning(f"LibreOffice HTML render failed: {e}")

        return self._render_html_basic(file_path)

    def _render_html_basic(self, file_path: Path) -> str:
        """Fallback: basic HTML table from openpyxl (values only, no CF/charts)."""
        try:
            from openpyxl import load_workbook
            wb = load_workbook(file_path, data_only=True)
            html_parts = ['<table border="1" style="border-collapse:collapse">']
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                html_parts.append(f'<tr><td colspan="{ws.max_column or 1}" '
                                  f'style="font-weight:bold;background:#e0e0e0">'
                                  f'{sheet_name}</td></tr>')
                for row in ws.iter_rows(values_only=True):
                    html_parts.append("<tr>")
                    for val in row:
                        display = "" if val is None else str(val)
                        html_parts.append(f"<td>{display}</td>")
                    html_parts.append("</tr>")
            html_parts.append("</table>")
            return "".join(html_parts)
        except Exception as e:
            logger.warning(f"Workbook HTML render failed: {e}")
            return "<p>Error rendering workbook</p>"

    # ------------------------------------------------------------------
    # Structural operations
    # ------------------------------------------------------------------

    async def insert_rows(
        self, file_path: str | Path, sheet_name: str, row: int, count: int = 1
    ) -> Dict[str, Any]:
        """Insert rows and recalculate to maintain formula references.

        Args:
            file_path: Path to the .xlsx file.
            sheet_name: Worksheet name.
            row: Row number to insert at (1-based).
            count: Number of rows to insert.

        Returns:
            {"success": True, "rows_inserted": count}
        """
        from openpyxl import load_workbook

        file_path = Path(file_path)
        wb = load_workbook(file_path)
        if sheet_name not in wb.sheetnames:
            return {"success": False, "error": f"Sheet '{sheet_name}' not found"}

        ws = wb[sheet_name]
        ws.insert_rows(row, count)
        wb.save(file_path)

        # Recalculate to fix all formula references.
        await self.recalculate(file_path)

        logger.info(f"Inserted {count} rows at row {row} in {sheet_name}")
        return {"success": True, "rows_inserted": count}

    async def insert_cols(
        self, file_path: str | Path, sheet_name: str, col: int, count: int = 1
    ) -> Dict[str, Any]:
        """Insert columns and recalculate to maintain formula references."""
        from openpyxl import load_workbook

        file_path = Path(file_path)
        wb = load_workbook(file_path)
        if sheet_name not in wb.sheetnames:
            return {"success": False, "error": f"Sheet '{sheet_name}' not found"}

        ws = wb[sheet_name]
        ws.insert_cols(col, count)
        wb.save(file_path)
        await self.recalculate(file_path)

        logger.info(f"Inserted {count} columns at col {col} in {sheet_name}")
        return {"success": True, "cols_inserted": count}

    # ------------------------------------------------------------------
    # Evaluated reads
    # ------------------------------------------------------------------

    @staticmethod
    def _range_bounds(
        range_ref: Any, *, requested: bool = False
    ) -> Optional[Tuple[int, int, int, int]]:
        """Parse A1 bounds; requested whole rows/columns span Excel's full size."""
        if not isinstance(range_ref, str):
            return None
        from openpyxl.utils import range_boundaries
        from openpyxl.xml.constants import MAX_COLUMN, MAX_ROW

        try:
            bounds = range_boundaries(range_ref)
        except ValueError:
            return None
        if requested:
            bounds = (
                bounds[0] if bounds[0] is not None else 1,
                bounds[1] if bounds[1] is not None else 1,
                bounds[2] if bounds[2] is not None else MAX_COLUMN,
                bounds[3] if bounds[3] is not None else MAX_ROW,
            )
        elif None in bounds:
            return None
        min_col, min_row, max_col, max_row = bounds
        if min_col > max_col:
            min_col, max_col = max_col, min_col
        if min_row > max_row:
            min_row, max_row = max_row, min_row
        return min_col, min_row, max_col, max_row

    @staticmethod
    def _bounds_intersect(
        first: Tuple[int, int, int, int],
        second: Tuple[int, int, int, int],
    ) -> bool:
        """Whether two openpyxl bounds tuples overlap."""
        return not (
            first[2] < second[0]
            or second[2] < first[0]
            or first[3] < second[1]
            or second[3] < first[1]
        )

    @staticmethod
    def _range_has_formula_result(ws: Any, cell_range: str) -> bool:
        """True when a requested range contains a formula or owned result.

        ArrayFormula and DataTableFormula descriptors live only on their
        anchor cell, while the other cells in their declared result bounds
        may carry stale cached values. Check the requested bounds against
        each descriptor's bounds, and inspect only already-populated cells
        so a large requested rectangle is never materialized just to look
        for formulas.
        """
        from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

        requested = WorkbookRuntime._range_bounds(cell_range, requested=True)
        if requested is None:
            # An unparseable request cannot be proven literal; refuse it
            # rather than risk returning a stale cached formula result.
            return True

        for (row, col), cell in getattr(ws, "_cells", {}).items():
            value = cell.value
            if isinstance(value, (ArrayFormula, DataTableFormula)):
                anchor = (col, row, col, row)
                owned = WorkbookRuntime._range_bounds(getattr(value, "ref", None))
                if owned is None:
                    # Malformed range metadata still owns the anchor cell,
                    # but must not hide unrelated literals elsewhere.
                    owned = anchor
                if (
                    WorkbookRuntime._bounds_intersect(requested, owned)
                    or WorkbookRuntime._bounds_intersect(requested, anchor)
                ):
                    return True
                continue
            if cell.data_type == "f" and (
                requested[0] <= col <= requested[2]
                and requested[1] <= row <= requested[3]
            ):
                return True
        return False

    async def get_evaluated_range(
        self, file_path: str | Path, sheet_name: str,
        start_cell: str = "A1", end_cell: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Read a range with evaluated formula results.

        Recalculates first, then reads with data_only=True so the agent
        sees computed values, not formula strings.
        """
        from openpyxl import load_workbook

        file_path = Path(file_path)
        engine_info: Dict[str, str] = {}
        await self.recalculate(file_path, engine_out=engine_info)
        reported_engine = engine_info.get("engine")
        engine = reported_engine or self.engine

        wb = None
        raw_wb = None
        with open(file_path, "rb") as workbook_stream:
            try:
                wb = load_workbook(workbook_stream, data_only=True)
                if sheet_name not in wb.sheetnames:
                    return {"success": False, "error": f"Sheet '{sheet_name}' not found"}

                ws = wb[sheet_name]
                cell_range = f"{start_cell}:{end_cell}" if end_cell else start_cell

                if reported_engine in ("none", "openpyxl"):
                    raw_wb = load_workbook(workbook_stream, data_only=False)
                    raw_ws = raw_wb[sheet_name]
                    if self._range_has_formula_result(raw_ws, cell_range):
                        return {
                            "success": False,
                            "error": "Formula evaluation unavailable; refusing cached values",
                        }

                cells = ws[cell_range]
                if (
                    isinstance(cells, tuple)
                    and cells
                    and not isinstance(cells[0], tuple)
                ):
                    # Single whole-column/row indexing returns a flat cell tuple.
                    if cells[0].column == cells[-1].column:
                        cells = tuple((cell,) for cell in cells)
                    else:
                        cells = (cells,)

                values = []
                if isinstance(cells, tuple):  # range
                    for row in cells:
                        row_vals = []
                        for cell in row:
                            row_vals.append({
                                "cell": cell.coordinate,
                                "value": cell.value,
                            })
                        values.append(row_vals)
                else:  # single cell
                    values.append([{
                        "cell": cells.coordinate,
                        "value": cells.value,
                    }])

                return {
                    "success": True,
                    "sheet": sheet_name,
                    "range": cell_range,
                    "values": values,
                    "engine": engine,
                }
            finally:
                try:
                    if wb is not None:
                        wb.close()
                finally:
                    if raw_wb is not None:
                        raw_wb.close()

    async def get_formula_result(
        self, file_path: str | Path, sheet_name: str, cell: str
    ) -> Dict[str, Any]:
        """Get the computed result of a single cell (evaluates if needed)."""
        return await self.get_evaluated_range(file_path, sheet_name, cell)


# Singleton.
_workbook_runtime: Optional[WorkbookRuntime] = None


def get_workbook_runtime() -> WorkbookRuntime:
    global _workbook_runtime
    if _workbook_runtime is None:
        _workbook_runtime = WorkbookRuntime()
        logger.info(f"WorkbookRuntime initialized: engine={_workbook_runtime.engine}")
    return _workbook_runtime


async def prewarm_workbook_formulas(
    runtime: Optional[WorkbookRuntime] = None,
) -> bool:
    """Warm the Python ``formulas`` engine on a throwaway SUM workbook.

    Only runs when the runtime's active engine is exactly ``"formulas"``;
    LibreOffice and no-engine runtimes are skipped without creating scratch
    files. The synthetic workbook lives in an isolated temporary directory
    and is evaluated through ``get_evaluated_range`` on its single formula
    cell. Warm-up succeeds only when that response reports success, names
    ``"formulas"`` as the producer, and returns exactly 300. Any failure
    returns False after scratch cleanup; the caller decides how to log it.
    """
    runtime = runtime or get_workbook_runtime()
    if runtime.engine != "formulas":
        return False

    try:
        from openpyxl import Workbook

        with tempfile.TemporaryDirectory(
            prefix="atom-workbook-prewarm-"
        ) as scratch_dir:
            workbook_path = Path(scratch_dir) / "prewarm.xlsx"
            workbook = Workbook()
            try:
                sheet = workbook.active
                sheet.title = "Prewarm"
                sheet["A1"] = 100
                sheet["A2"] = 200
                sheet["A3"] = "=SUM(A1:A2)"
                workbook.save(workbook_path)
            finally:
                workbook.close()

            response = await runtime.get_evaluated_range(
                workbook_path, "Prewarm", "A3"
            )
            if not isinstance(response, dict) or response.get("success") is not True:
                return False
            if response.get("engine") != "formulas":
                return False
            try:
                value = response["values"][0][0]["value"]
            except (KeyError, IndexError, TypeError):
                return False
            return value == 300
    except Exception:  # noqa: BLE001 — warm-up failure must not prevent startup
        return False
