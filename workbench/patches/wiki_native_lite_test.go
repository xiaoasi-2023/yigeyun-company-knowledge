package repository

import (
    "context"
    "testing"

    "github.com/Tencent/WeKnora/internal/types"
    "github.com/stretchr/testify/require"
)

// Validate actual SQLite source matching, legacy refs, isolation and literal metacharacters.
func TestNativeLiteSourceRefs(t *testing.T) {
    db := setupWikiPagesTestDB(t)
    repo := &wikiPageRepository{db: db}
    ctx := context.Background()
    sourceID := `source_%"\unicode`
    makeSource := func(kb, slug, ref string) {
        page := makeWikiPage(kb, slug, types.WikiPageTypeSummary, types.WikiPageStatusPublished)
        page.SourceRefs = types.StringArray{ref}
        require.NoError(t, db.Create(page).Error)
    }
    makeSource("kb-one", "summary/exact", sourceID)
    makeSource("kb-one", "summary/legacy", sourceID+"|title")
    makeSource("kb-one", "summary/unrelated", "source_Xother")
    makeSource("kb-two", "summary/other-kb", sourceID)
    pages, err := repo.ListBySourceRef(ctx, "kb-one", sourceID)
    require.NoError(t, err)
    require.Len(t, pages, 2)
    slugs, err := repo.ListSlugsBySourceRef(ctx, "kb-one", sourceID)
    require.NoError(t, err)
    require.ElementsMatch(t, []string{"summary/exact", "summary/legacy"}, slugs)
    summaries, err := repo.ListSummariesByKnowledgeIDs(ctx, "kb-one", []string{sourceID, "missing"})
    require.NoError(t, err)
    require.Len(t, summaries, 1)
    require.Contains(t, summaries[sourceID], "body of summary/")
}
