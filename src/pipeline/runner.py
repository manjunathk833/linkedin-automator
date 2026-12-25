from __future__ import annotations

from typing import Any

import uvicorn

from src.filter.job_filter import LinkedInJobFilter
from src.ingestion.ats_discovery import ATSDiscoveryCoordinator
from src.scraper.job_finder import LinkedInJobFinder
from src.tailor.knowledge_translator import KnowledgeBankTranslator


class JobSearchPipelineRunner:
    """
    Decoupled Orchestrator executing the end-to-end job discovery, AI tailoring,
    experience filtering, and dashboard approval pipeline across all sources.
    """

    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.use_ai = config.get("llm", {}).get("use_ai", True)
        self.last_posts_discovered: list[dict[str, Any]] = []
        self.last_linkedin_telemetry: dict[str, Any] = {}
        self.last_track1_telemetry: dict[str, Any] = {}
        self.last_filter_summary: dict[str, Any] = {}

    def run_sync_stage(self) -> dict[str, Any]:
        """Stage 1: Ingests candidate_notes.md and translates to master_knowledge_bank.json."""
        print("\n" + "=" * 60)
        print("  STAGE 1: TRANSLATING CANDIDATE NOTES TO KNOWLEDGE BANK")
        print("=" * 60)
        translator = KnowledgeBankTranslator(use_ai=self.use_ai)
        res = translator.sync_notes_to_knowledge_bank()
        print(f"✅ STAGE 1 COMPLETE: Added {res.get('added', 0)} new STAR achievement(s).\n")
        return res

    async def run_search_stage(
        self,
        source: str = "all",
        headless: bool | None = None,
        skip_static_ats: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Stage 2: Runs unified multi-source discovery (Direct Keyless ATS + LinkedIn Multi-Channel + Social Posts)
        with AI resume tailoring and cross-source deduplication.
        """
        discovery_cfg = dict(self.config.get("discovery", {}))
        if headless is not None:
            discovery_cfg["headless"] = headless

        target_source = (source or discovery_cfg.get("source", "all")).lower().strip()
        print("\n" + "=" * 60)
        print(f"  STAGE 2: UNIFIED JOB DISCOVERY & AI TAILORING (Target: {target_source.upper()})")
        print("=" * 60)

        ats_saved_paths: list[str] = []
        linkedin_jobs: list[dict[str, Any]] = []

        # -------------------------------------------------------------
        # TRACK 1: DIRECT KEYLESS ATS & TECH PORTALS INGESTION
        # (Greenhouse, Lever, Ashby, Workday, Hirist, Instahyre)
        # -------------------------------------------------------------
        if target_source in ["all", "ats", "trio", "portals"]:
            print("\n" + "-" * 55)
            print("  🌐 [TRACK 1] DIRECT KEYLESS ATS & TECH PORTALS INGESTION")
            print("-" * 55)
            try:
                coordinator = ATSDiscoveryCoordinator(use_ai=self.use_ai)
                ats_max_age = float(discovery_cfg.get("ats_max_age_days", 3.0))
                listings = []
                if target_source in ["all", "ats", "trio"] and not skip_static_ats:
                    ats_listings = await coordinator.ingest_all_sources(
                        filter_sdet=True, max_age_days=ats_max_age, enforce_tier_gate=True
                    )
                    listings.extend(ats_listings)
                elif skip_static_ats:
                    print(
                        "⚡ Skipping redundant local 1,119-board ATS poll (Cloud CI origin/ci-job-drops synced <6h ago)."
                    )
                if target_source in ["all", "ats", "trio", "portals"]:
                    portal_listings = await coordinator.ingest_direct_portals(filter_sdet=True)
                    listings.extend(portal_listings)

                ats_saved_paths = coordinator.save_listings_to_queue(listings, tailor=True)
                prov_tel = getattr(coordinator, "last_ingestion_telemetry", {})
                portal_tel = getattr(coordinator, "last_portal_telemetry", {})
                orgs_polled = sum(int(v.get("orgs_polled", 0)) for v in prov_tel.values())
                self.last_track1_telemetry = {
                    "status": "OK",
                    "orgs_polled": orgs_polled,
                    "providers_count": len(prov_tel),
                    "ats_retained": len(listings),
                    "ats_queued": len(ats_saved_paths),
                    "provider_telemetry": prov_tel,
                    "portal_telemetry": portal_tel,
                }
                print(f"✅ Track 1 Complete: {len(ats_saved_paths)} enterprise & direct portal role(s) queued.\n")
            except Exception as e:
                self.last_track1_telemetry = {"status": f"ERROR: {e}", "ats_queued": 0}
                print(f"⚠️ Track 1 (ATS Ingestion) encountered warning: {e}\n")
        elif target_source in ["hirist", "instahyre"]:
            print("\n" + "-" * 55)
            print(f"  🌐 DIRECT TECH PORTAL INGESTION ({target_source.upper()})")
            print("-" * 55)
            try:
                coordinator = ATSDiscoveryCoordinator(use_ai=self.use_ai)
                if target_source == "hirist":
                    portal_listings = await coordinator.hirist.fetch_jobs(
                        query="SDET", location="bangalore", filter_sdet=True
                    )
                else:
                    portal_listings = await coordinator.instahyre.fetch_opportunities_via_browser(
                        headless=True, limit=25, filter_sdet=True
                    )
                    if not portal_listings:
                        for slug in coordinator.instahyre.CURATED_SLUGS[:2]:
                            portal_listings.extend(
                                await coordinator.instahyre.fetch_feed_jobs(slug=slug, filter_sdet=True)
                            )
                ats_saved_paths = coordinator.save_listings_to_queue(portal_listings, tailor=True)
                print(
                    f"✅ {target_source.capitalize()} Portal Ingestion Complete: {len(ats_saved_paths)} role(s) queued.\n"
                )
            except Exception as e:
                print(f"⚠️ {target_source.capitalize()} Ingestion encountered warning: {e}\n")

        # -------------------------------------------------------------
        # TRACK 2: LINKEDIN MULTI-CHANNEL DISCOVERY (Search, Rec, Posts, Sim)
        # -------------------------------------------------------------
        track2_yield: dict[str, int] = {}
        track2_verdict = "NOT_RUN"
        track2_auth: dict[str, Any] = {}
        if target_source in ["all", "linkedin", "sniper"]:
            print("\n" + "-" * 55)
            if target_source == "sniper":
                print("  🎯 [TRACK 2] LINKEDIN MIDDAY SNIPER (<24H FRESH DROPS ONLY)")
            else:
                print("  💼 [TRACK 2] LINKEDIN MULTI-CHANNEL STEALTH DISCOVERY")
            print("-" * 55)
            profiles = self.config.get("search_profiles", [])
            if profiles:
                try:
                    finder = LinkedInJobFinder(use_ai=self.use_ai)
                    active_disc_cfg = dict(discovery_cfg)
                    if target_source == "sniper":
                        active_disc_cfg.update(
                            {
                                "enable_sniper_fresh_drops": True,
                                "enable_sniper_24h": True,
                                "max_pages_per_search": 0,
                                "enable_deep_search": False,
                                "enable_recommended_feed": False,
                                "enable_jobs_hub_collections": False,
                                "enable_target_company_pages": False,
                                "enable_company_pages": False,
                                "enable_recruiter_posts": False,
                                "enable_similar_jobs": False,
                            }
                        )
                    linkedin_jobs = await finder.search_all_channels(profiles, discovery_config=active_disc_cfg)
                    track2_yield = dict(getattr(finder, "channel_yield", {}))
                    track2_verdict = getattr(finder, "last_yield_verdict", "OK")
                    track2_auth = dict(getattr(finder, "last_auth_status", {}))
                    print(
                        f"✅ Track 2 Complete: {len(linkedin_jobs)} LinkedIn job(s) queued "
                        f"[verdict={track2_verdict}, raw_cards={track2_yield}].\n"
                    )
                except Exception as e:
                    track2_verdict = "ERROR"
                    print(f"⚠️ Track 2 (LinkedIn Discovery) encountered warning: {e}\n")
            else:
                print("ℹ️ No search_profiles found in config.yaml for LinkedIn.\n")

        # -------------------------------------------------------------
        # TRACK 3: LINKEDIN INBOUND SOCIAL HIRING POSTS & LEADS
        # -------------------------------------------------------------
        posts_discovered: list[dict[str, Any]] = []
        track3_raw_scanned = 0
        track3_verdict = "NOT_RUN"
        track3_auth: dict[str, Any] = {}
        if target_source in ["all", "linkedin", "posts", "sniper"]:
            print("\n" + "-" * 55)
            print("  📢 [TRACK 3] LINKEDIN SOCIAL HIRING POSTS & LEADS SCOUTING")
            print("-" * 55)
            try:
                from src.posts.post_tracker import LinkedInPostTracker
                from src.storage.database import ApplicationDatabase

                tracker = LinkedInPostTracker(db=ApplicationDatabase())
                date_filter = (
                    "past-24h" if target_source == "sniper" else discovery_cfg.get("posts_date_filter", "past-72h")
                )
                is_headless = discovery_cfg.get("headless", True)
                posts_discovered = await tracker.discover_posts(date_filter=date_filter, headless=is_headless)
                track3_raw_scanned = int(getattr(tracker, "last_raw_updates_scanned", 0))
                track3_verdict = getattr(tracker, "last_yield_verdict", "OK")
                track3_auth = dict(getattr(tracker, "last_auth_status", {}))
                print(
                    f"✅ Track 3 Complete: {len(posts_discovered)} inbound hiring lead(s) banked into SQLite "
                    f"[verdict={track3_verdict}, raw_scanned={track3_raw_scanned}].\n"
                )
            except Exception as e:
                track3_verdict = "ERROR"
                print(f"⚠️ Track 3 (Hiring Posts Discovery) encountered warning: {e}\n")

        self.last_posts_discovered = posts_discovered
        self.last_linkedin_telemetry = {
            "track2_channel_yield": track2_yield,
            "track2_verdict": track2_verdict,
            "track2_auth": track2_auth,
            "track3_raw_updates_scanned": track3_raw_scanned,
            "track3_verdict": track3_verdict,
            "track3_auth": track3_auth,
            "is_authenticated": bool(
                track2_auth.get("is_authenticated", True) and track3_auth.get("is_authenticated", True)
            ),
        }

        total_seeded = len(ats_saved_paths) + len(linkedin_jobs)
        print("=" * 60)
        print(f"🎉 STAGE 2 COMPLETE: {total_seeded} job(s) staged | {len(posts_discovered)} social lead(s) banked")
        print(f"   • Direct Enterprise ATS Jobs: {len(ats_saved_paths)}")
        print(f"   • LinkedIn Multi-Channel Jobs: {len(linkedin_jobs)}")
        print(f"   • Inbound Social Posts & Leads: {len(posts_discovered)}")
        print("=" * 60 + "\n")

        if target_source == "sniper" and linkedin_jobs:
            self.run_filter_stage()

        return linkedin_jobs

    def run_filter_stage(self) -> dict[str, Any]:
        """Stage 3: Runs standalone experience-level threshold filter on pending queue."""
        print("\n" + "=" * 60)
        print("  STAGE 3: RUNNING EXPERIENCE-LEVEL FILTER ENGINE")
        print("=" * 60)
        job_filter = LinkedInJobFilter()
        res = job_filter.filter_pending_queue()
        self.last_filter_summary = res if isinstance(res, dict) else {}
        print("✅ STAGE 3 COMPLETE: Queue filtering finished.\n")
        return self.last_filter_summary

    def run_dashboard_stage(self):
        """Stage 4: Launches FastAPI Approval Gate Web Dashboard on http://127.0.0.1:8000."""
        try:
            from src.ingestion.ci_sync import CISyncIngestor

            sync_res = CISyncIngestor(use_ai=False).sync_latest_drops(fetch_remote=True, enforce_tier_gate=True)
            if sync_res.get("ingested_count", 0) > 0:
                print(f"📥 Auto-onboarded {sync_res['ingested_count']} fresh CI drop(s) into pending_queue/!")
        except Exception:
            pass
        print("\n" + "=" * 60)
        print("  STAGE 4: LAUNCHING APPROVAL GATE DASHBOARD")
        print("  Access UI at: http://127.0.0.1:8000")
        print("=" * 60 + "\n")
        uvicorn.run("src.ui.app:app", host="127.0.0.1", port=8000, reload=True, reload_dirs=["src"])

    async def run_full_pipeline(
        self,
        skip_sync: bool = False,
        launch_ui: bool = True,
        source: str = "all",
        headless: bool = False,
    ):
        """Orchestrates Stages 1 -> 2 -> 3 -> 4 sequentially across all sources."""
        print("\n" + "🚀 " + "=" * 58)
        print("  STARTING ONE-SHOT AUTOMATED UNIFIED JOB SEARCH & TAILORING PIPELINE")
        print("=" * 60)

        # Stage 1: Sync Notes
        if not skip_sync:
            self.run_sync_stage()
        else:
            print("\n⏭️  Skipping Stage 1 (Knowledge Sync requested skip)")

        # Stage 2: Unified Search & Tailor
        await self.run_search_stage(source=source, headless=headless)

        # Stage 3: Filter Queue
        self.run_filter_stage()

        # Stage 4: Dashboard
        if launch_ui:
            self.run_dashboard_stage()
        else:
            print("\n💡 Pipeline complete! (Dashboard launch skipped via --no-dashboard)")
            print("👉 Run `python main.py dashboard` anytime to approve pending jobs.")
