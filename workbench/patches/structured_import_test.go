package types

import (
    "encoding/json"
    "testing"
)

func TestNativeStructuredImportWikiOverride(t *testing.T) {
    var absent *KnowledgeProcessOverrides
    if !absent.ShouldGenerateWiki() || !(&KnowledgeProcessOverrides{}).ShouldGenerateWiki() {
        t.Fatal("normal uploads must keep automatic Wiki generation")
    }
    for _, expected := range []bool{false, true} {
        original := KnowledgeProcessOverrides{WikiEnabled: &expected}
        raw, err := json.Marshal(original)
        if err != nil { t.Fatal(err) }
        var restored KnowledgeProcessOverrides
        if err := json.Unmarshal(raw, &restored); err != nil { t.Fatal(err) }
        if restored.ShouldGenerateWiki() != expected { t.Fatal("override lost during metadata round trip") }
    }
}
