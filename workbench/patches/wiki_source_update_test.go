package types

import (
    "encoding/json"
    "testing"
)

func TestNativeWikiSourceUpdateRequest(t *testing.T) {
    var absent WikiPageUpdateRequest
    if err := json.Unmarshal([]byte(`{"content":"body"}`), &absent); err != nil {
        t.Fatal(err)
    }
    if absent.SourceRefs != nil || absent.ChunkRefs != nil {
        t.Fatal("content-only edits must preserve existing references")
    }
    var replacement WikiPageUpdateRequest
    if err := json.Unmarshal([]byte(`{"source_refs":["new-document|source"],"chunk_refs":[]}`), &replacement); err != nil {
        t.Fatal(err)
    }
    if replacement.SourceRefs == nil || len(*replacement.SourceRefs) != 1 || (*replacement.SourceRefs)[0] != "new-document|source" {
        t.Fatal("document references must survive request decoding")
    }
    if replacement.ChunkRefs == nil || len(*replacement.ChunkRefs) != 0 {
        t.Fatal("an explicit empty array must clear old chunk references")
    }
    var empty WikiPageUpdateRequest
    if err := json.Unmarshal([]byte(`{"source_refs":[],"chunk_refs":null}`), &empty); err != nil {
        t.Fatal(err)
    }
    if empty.SourceRefs == nil || len(*empty.SourceRefs) != 0 || empty.ChunkRefs != nil {
        t.Fatal("empty and omitted/null references must remain distinct")
    }
    if err := json.Unmarshal([]byte(`{"source_refs":[123]}`), &WikiPageUpdateRequest{}); err == nil {
        t.Fatal("invalid reference types must be rejected")
    }
}
