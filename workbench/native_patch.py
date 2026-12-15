"""Narrow SQLite compatibility fix for the pinned upstream v0.9.0 source.

Only the ignored vendor checkout is changed. Preserve the PostgreSQL paths.
Refuse to patch an unknown source shape instead of guessing during upgrades.
"""
from pathlib import Path

from workbench.common import ROOT, SOURCE

PREDICATE = """// Native Lite adapter: match complete JSON values without LIKE wildcards.
const sqliteWikiSourceRefPredicate = `EXISTS (
    SELECT 1 FROM json_each(COALESCE(wiki_pages.source_refs, '[]')) AS wiki_source
    WHERE wiki_source.type = 'text' AND
    (wiki_source.value = ? OR substr(wiki_source.value, 1, length(?)) = ?)
)`

"""


def apply():
    file = SOURCE / "internal/application/repository/wiki_page.go"
    source = file.read_text(encoding="utf-8")
    if "const sqliteWikiSourceRefPredicate" not in source:
        changes = [
            ("// ListBySourceRef retrieves all wiki pages", PREDICATE + "// ListBySourceRef retrieves all wiki pages"),
            ("func (r *wikiPageRepository) ListBySourceRef(ctx context.Context, kbID string, sourceKnowledgeID string) ([]*types.WikiPage, error) {",
             """func (r *wikiPageRepository) ListBySourceRef(ctx context.Context, kbID string, sourceKnowledgeID string) ([]*types.WikiPage, error) {
    if r.wikiDialect() == "sqlite" {
        var pages []*types.WikiPage
        prefix := sourceKnowledgeID + "|"
        err := r.db.WithContext(ctx).Where("knowledge_base_id = ?", kbID).
            Where(sqliteWikiSourceRefPredicate, sourceKnowledgeID, prefix, prefix).Find(&pages).Error
        return pages, err
    }"""),
            ("func (r *wikiPageRepository) ListSlugsBySourceRef(ctx context.Context, kbID string, sourceKnowledgeID string) ([]string, error) {",
             """func (r *wikiPageRepository) ListSlugsBySourceRef(ctx context.Context, kbID string, sourceKnowledgeID string) ([]string, error) {
    if r.wikiDialect() == "sqlite" {
        var slugs []string
        prefix := sourceKnowledgeID + "|"
        err := r.db.WithContext(ctx).Model(&types.WikiPage{}).Where("knowledge_base_id = ?", kbID).
            Where(sqliteWikiSourceRefPredicate, sourceKnowledgeID, prefix, prefix).Pluck("slug", &slugs).Error
        return slugs, err
    }"""),
            ("\t\tneedle, err := json.Marshal([]string{kid})", """        if r.wikiDialect() == "sqlite" {
            clauses = append(clauses, sqliteWikiSourceRefPredicate)
            prefix := kid + "|"
            args = append(args, kid, prefix, prefix)
            continue
        }
\t\tneedle, err := json.Marshal([]string{kid})"""),
        ]
        for old, new in changes:
            if source.count(old) != 1:
                raise RuntimeError("Upstream Wiki source changed; review the native patch before building")
            source = source.replace(old, new, 1)
        file.write_text(source, encoding="utf-8", newline="\n")
    fixture = ROOT / "workbench/patches/wiki_native_lite_test.go"
    (file.parent / fixture.name).write_bytes(fixture.read_bytes())
    apply_structured_import()
    apply_wiki_source_updates()
    from workbench.native_portal import patch_backend
    patch_backend()
    return file


def apply_structured_import():
    """Already curated documents can retain their navigation without another LLM rewrite."""
    file = SOURCE / "internal/types/knowledge_process.go"
    source = file.read_text(encoding="utf-8")
    if "func (o *KnowledgeProcessOverrides) ShouldGenerateWiki()" not in source:
        anchor = "type KnowledgeProcessOverrides struct {"
        if source.count(anchor) != 1:
            raise RuntimeError("Review upstream process overrides before applying the import patch")
        source = source.replace(anchor, anchor + '\n\t// Native import: nil preserves automatic Wiki for normal uploads.\n\tWikiEnabled *bool `json:"wiki_enabled,omitempty"`', 1)
        source += """
// ShouldGenerateWiki allows curated local imports to supply source-linked navigation.
// This never enables Wiki when the knowledge base itself has it disabled.
func (o *KnowledgeProcessOverrides) ShouldGenerateWiki() bool {
    return o == nil || o.WikiEnabled == nil || *o.WikiEnabled
}
"""
        file.write_text(source, encoding="utf-8", newline="\n")
    post = SOURCE / "internal/application/service/knowledge_post_process.go"
    source = post.read_text(encoding="utf-8")
    if "processOverrides.ShouldGenerateWiki()" not in source:
        changes = [
            ("willSpawnWiki := kb.IndexingStrategy.WikiEnabled && len(textChunks) > 0",
             "willSpawnWiki := kb.IndexingStrategy.WikiEnabled && processOverrides.ShouldGenerateWiki() && len(textChunks) > 0"),
            ("case knowledge.ParseStatus == types.ParseStatusFinalizing && kb.IndexingStrategy.WikiEnabled:",
             "case knowledge.ParseStatus == types.ParseStatusFinalizing && willSpawnWiki:"),
        ]
        for old, new in changes:
            if source.count(old) != 1:
                raise RuntimeError("Review upstream Wiki scheduling before applying the import patch")
            source = source.replace(old, new, 1)
        post.write_text(source, encoding="utf-8", newline="\n")
    fixture = ROOT / "workbench/patches/structured_import_test.go"
    (file.parent / fixture.name).write_bytes(fixture.read_bytes())


def apply_wiki_source_updates():
    """Keep a curated page's references aligned when its source version changes."""
    file = SOURCE / "internal/types/wiki_page.go"
    source = file.read_text(encoding="utf-8")
    if 'json:"source_refs,omitempty"' not in source:
        anchor = '\tAliases  *StringArray `json:"aliases,omitempty"`'
        if source.count(anchor) != 1:
            raise RuntimeError("Review upstream Wiki update fields before applying the source-reference patch")
        source = source.replace(anchor, anchor + '''
    // Native mirror: omitted references preserve stored provenance; [] clears it.
    SourceRefs *StringArray `json:"source_refs,omitempty"`
    ChunkRefs *StringArray `json:"chunk_refs,omitempty"`''', 1)
        file.write_text(source, encoding="utf-8", newline="\n")
    if 'json:"chunk_refs,omitempty"' not in source:
        raise RuntimeError("Incomplete upstream Wiki reference update fields")
    file = SOURCE / "internal/handler/wiki_page.go"
    source = file.read_text(encoding="utf-8")
    if "if req.SourceRefs != nil" not in source:
        anchor = '\tif req.Aliases != nil {\n\t\tpage.Aliases = *req.Aliases\n\t}'
        if source.count(anchor) != 1:
            raise RuntimeError("Review upstream Wiki update merging before applying the source-reference patch")
        source = source.replace(anchor, anchor + '''
    if req.SourceRefs != nil {
        page.SourceRefs = append(types.StringArray{}, (*req.SourceRefs)...)
    }
    if req.ChunkRefs != nil {
        page.ChunkRefs = append(types.StringArray{}, (*req.ChunkRefs)...)
    }''', 1)
        file.write_text(source, encoding="utf-8", newline="\n")
    if "if req.ChunkRefs != nil" not in source:
        raise RuntimeError("Incomplete upstream Wiki reference update merging")
    fixture = ROOT / "workbench/patches/wiki_source_update_test.go"
    (SOURCE / "internal/types" / fixture.name).write_bytes(fixture.read_bytes())


if __name__ == "__main__":
    print(str(apply()).encode("unicode_escape").decode("ascii"))
