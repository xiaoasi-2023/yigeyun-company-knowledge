package router

import (
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"
)

func TestProjectWorkspaceFramePolicy(t *testing.T) {
	for _, tt := range []struct {
		name, enabled, host, destination, csp, xfo string
	}{
		{"local frame", "1", "127.0.0.1:18965", "iframe", "frame-ancestors 'self' http://127.0.0.1:18865", ""},
		{"direct navigation", "1", "127.0.0.1:18965", "document", "frame-ancestors 'self'", "SAMEORIGIN"},
		{"different host", "1", "example.test:18965", "iframe", "frame-ancestors 'self'", "SAMEORIGIN"},
		{"disabled", "", "127.0.0.1:18965", "iframe", "frame-ancestors 'self'", "SAMEORIGIN"},
	} {
		t.Run(tt.name, func(t *testing.T) {
			t.Setenv("PROJECT_HARNESS_FRAME_ENABLED", tt.enabled)
			response := httptest.NewRecorder()
			ctx, _ := gin.CreateTestContext(response)
			ctx.Request = httptest.NewRequest("GET", "http://"+tt.host+"/platform/project/network", nil)
			ctx.Request.Header.Set("Sec-Fetch-Dest", tt.destination)
			setProjectWorkspaceFramePolicy(ctx)
			for name, want := range map[string]string{
				"Content-Security-Policy": tt.csp,
				"X-Frame-Options": tt.xfo,
				"Vary": "Sec-Fetch-Dest",
			} {
				if got := response.Header().Get(name); got != want {
					t.Errorf("%s = %q, want %q", name, got, want)
				}
			}
		})
	}
}
