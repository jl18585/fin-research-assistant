"""A repeated agent search brings excerpts that were not shown yet (found in the V3 regression run:
five reworded searches of one filing kept returning the same eight passages, and the one that held
the answer, a little further down the ranking, never came up)."""

from app.orchestration import agent
from app.orchestration.fixed_pipeline import PipelineConfig
from app.retrieval.filters import Company, QueryFilters
from app.retrieval.keyword import Hit
from app.retrieval.search import SearchConfig, SearchResult


def _hit(i: int) -> Hit:
    return Hit(chunk_id=i, score=1.0 / i, doc_key="ACME_2022_10K", ticker="ACME", company="Acme", fiscal_year=2022,
               fiscal_period="FY", form_type="10-K", report_date=None, section="Item 1", page_start=None, page_end=None,
               chunk_type="text", text=f"passage {i}", meta={})


def test_repeated_search_goes_further_down_the_ranking(monkeypatch):
    depths = []

    def fake_search(db, question, cfg, companies, embedder):
        depths.append(cfg.k)
        statements = [_hit(1000), _hit(1001)]                       # pinned in front, besides the k ranked hits
        ranked = [_hit(i) for i in range(1, cfg.k + 1)]
        return SearchResult(hits=statements + ranked, parsed=QueryFilters(),
                            applied=QueryFilters(doc_keys=["ACME_2022_10K"]), rankings={"statements": [1000, 1001]})
    monkeypatch.setattr(agent, "search", fake_search)
    run = agent._Run(None, None, "q", PipelineConfig(search=SearchConfig()), [Company("ACME", "Acme")], None)
    request = [{"company": "ACME", "fiscal_year": 2022, "form": "10-K", "query": "employees"}]

    _, first = run.do_search(request)
    assert depths == [agent.SEARCH_K]                                # the first search is as before
    assert first["searches"][0]["new_chunks"] == [1000, 1001] + list(range(1, agent.SEARCH_K + 1))

    text, second = run.do_search(request)
    assert second["searches"][0]["new_chunks"] == list(range(agent.SEARCH_K + 1, 2 * agent.SEARCH_K + 1))
    assert second["searches"][0]["repeated_chunks"] == agent.SEARCH_K + 2 and "already shown" in text

    for _ in range(8):
        run.do_search(request)
    assert max(depths) == agent.SEARCH_DEPTH_MAX                     # and it stops somewhere
