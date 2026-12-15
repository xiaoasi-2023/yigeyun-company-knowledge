package router

import (
	"os"

	"github.com/gin-gonic/gin"
)

// setProjectWorkspaceFramePolicy permits the local Harness to host the
// knowledge SPA while preserving the browser's ancestor checks.
func setProjectWorkspaceFramePolicy(c *gin.Context) {
	c.Writer.Header().Add("Vary", "Sec-Fetch-Dest")
	if os.Getenv("PROJECT_HARNESS_FRAME_ENABLED") == "1" &&
		c.Request.Host == "127.0.0.1:18965" &&
		c.GetHeader("Sec-Fetch-Dest") == "iframe" {
		c.Header("Content-Security-Policy", "frame-ancestors 'self' http://127.0.0.1:18865")
		return
	}
	c.Header("X-Frame-Options", "SAMEORIGIN")
	c.Header("Content-Security-Policy", "frame-ancestors 'self'")
}
