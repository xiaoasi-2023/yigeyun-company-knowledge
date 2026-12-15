package router

import (
    "context"
    "io"
    "net/http"
    "net/http/httptest"
    "net/url"
    "strings"
    "testing"
    "github.com/gin-gonic/gin"
)

func TestNativeProjectProxy(t *testing.T) {
    gin.SetMode(gin.ReleaseMode)
    calls := 0
    expectedHost := ""
    expectedPath, expectedQuery := "/studio/api/state", "version=1"
    upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
        calls++
        if r.URL.Path != expectedPath || r.URL.RawQuery != expectedQuery {t.Error("Source locator changed")}
        if r.Host != expectedHost {t.Error("Host not rewritten")}
        if r.Header.Get("X-Project-Proxy") != "fixture-private" {t.Error("Missing service identity")}
        for _, name := range []string{"Cookie", "Authorization", "Origin", "X-API-Key", "X-Tenant-ID"} {
            if r.Header.Get(name) != "" {t.Errorf("Unexpected forwarded header: %s", name)}
        }
        w.Header().Set("Content-Type", "application/json")
        w.WriteHeader(202)
        _, _ = io.WriteString(w, `{"fixture":true}`)
    }))
    defer upstream.Close()
    target, _ := url.Parse(upstream.URL)
    expectedHost = target.Host
    router := gin.New()
    router.Any("/studio/api/*path", projectStudioProxy(target,"fixture-private",func(c *gin.Context)bool{return c.GetHeader("Authorization")=="Bearer fixture-owner"}))
    cases := []struct{host,origin,auth,client string; status int}{
        {"127.0.0.1:18965","http://127.0.0.1:18965","Bearer fixture-owner","1",202},
        {"127.0.0.1:18965","","","1",401},
        {"127.0.0.1:18965","","Bearer other-user","1",401},
        {"evil.test:18965","","Bearer fixture-owner","1",403},
        {"127.0.0.1:18965","https://evil.test","Bearer fixture-owner","1",403},
        {"127.0.0.1:18965","http://127.0.0.1:18966","Bearer fixture-owner","1",403},
        {"127.0.0.1:18965","","Bearer fixture-owner","",403},
    }
    for _, item := range cases {
        request := httptest.NewRequest(http.MethodPost,"http://"+item.host+"/studio/api/state?version=1",strings.NewReader(`{}`))
        request.Header.Set("Origin",item.origin); request.Header.Set("Authorization",item.auth)
        request.Header.Set("X-Studio-Client",item.client); request.Header.Set("Cookie","fixture=secret")
        request.Header.Set("X-API-Key","fixture-key"); request.Header.Set("X-Tenant-ID","other")
        request.Header.Set("X-Project-Proxy","attacker-cannot-override")
        ctx, cancel := context.WithCancel(request.Context())
        response := httptest.NewRecorder(); router.ServeHTTP(response,request.WithContext(ctx)); cancel()
        if response.Code != item.status {t.Errorf("%s %s: got %d want %d",item.host,item.origin,response.Code,item.status)}
    }
    if calls != 1 {t.Fatalf("Denied request reached worker: %d calls", calls)}
    expectedPath, expectedQuery = "/studio/api/native-sync", ""
    request := httptest.NewRequest(http.MethodPost,"http://127.0.0.1:18965/studio/api/native-sync",strings.NewReader(`{}`))
    request.Header.Set("Origin", "http://127.0.0.1:18965")
    request.Header.Set("Authorization", "Bearer fixture-owner")
    request.Header.Set("X-Studio-Client", "1")
    request.Header.Set("Cookie", "fixture=secret")
    response := httptest.NewRecorder()
    ctx, cancel := context.WithCancel(request.Context())
    defer cancel()
    router.ServeHTTP(response, request.WithContext(ctx))
    if response.Code != 202 || calls != 2 {t.Fatal("Bounded sync proxy did not preserve the authenticated transport")}
}
