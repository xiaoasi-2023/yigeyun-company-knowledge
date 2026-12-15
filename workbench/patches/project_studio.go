package router

// Local project extension. Original WeKnora UI and routes remain the product
// shell; only the bounded learning API is proxied to the local Python worker.
import (
    "net"
    "net/http"
    "net/http/httputil"
    "net/url"
    "os"
    "strings"
    "time"

    "github.com/gin-gonic/gin"
    "github.com/Tencent/WeKnora/internal/types/interfaces"
)

func serveProjectStudio(r *gin.Engine, users interfaces.UserService) {
    target, _ := url.Parse("http://127.0.0.1:18966")
    token, email := os.Getenv("PROJECT_BRIDGE_TOKEN"), os.Getenv("PROJECT_OWNER_EMAIL")
    // Registered after the native Auth middleware. An API key or a different
    // account must never gain access to the single-user project memory.
    owner := func(c *gin.Context) bool {
        if users == nil || email == "" || !strings.HasPrefix(c.GetHeader("Authorization"), "Bearer ") {return false}
        user, err := users.GetCurrentUser(c.Request.Context())
        return err == nil && user != nil && user.IsActive && user.Email == email
    }
    r.Any("/studio/api/*path", projectStudioProxy(target, token, owner))
}

func projectStudioProxy(target *url.URL, token string, owner func(*gin.Context) bool) gin.HandlerFunc {
    proxy := httputil.NewSingleHostReverseProxy(target)
    director := proxy.Director
    proxy.Director = func(request *http.Request) {
        director(request)
        request.Host = target.Host
        request.Header.Del("Origin")
        request.Header.Del("Cookie")
        request.Header.Del("Authorization")
        request.Header.Del("X-API-Key")
        request.Header.Del("X-Tenant-ID")
        request.Header.Del("X-Forwarded-Host")
        request.Header.Set("X-Project-Proxy", token)
    }
    proxy.Transport = &http.Transport{
        DialContext: (&net.Dialer{Timeout: 3*time.Second, KeepAlive: 30*time.Second}).DialContext,
        ResponseHeaderTimeout: 60*time.Second, MaxConnsPerHost: 8, MaxIdleConnsPerHost: 4,
    }
    proxy.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
        w.Header().Set("Content-Type", "application/json")
        w.WriteHeader(http.StatusBadGateway)
        _, _ = w.Write([]byte(`{"detail":"Project learning service is unavailable"}`))
    }
    // Mirroring source files and Wiki pages can take longer than ordinary reads.
    // Keep the normal request budget while allowing this bounded local operation.
    syncProxy := *proxy
    syncTransport := proxy.Transport.(*http.Transport).Clone()
    syncTransport.ResponseHeaderTimeout = 5*time.Minute
    syncProxy.Transport = syncTransport
    return func(c *gin.Context) {
        host := c.Request.Host
        origin := c.GetHeader("Origin")
        if (host != "127.0.0.1:18965" && host != "localhost:18965") || (origin != "" && origin != "http://"+host) {
            c.AbortWithStatusJSON(http.StatusForbidden, gin.H{"detail":"Local same-origin project access only"}); return
        }
        if c.Request.Method != http.MethodGet && c.Request.Method != http.MethodHead && c.GetHeader("X-Studio-Client") != "1" {
            c.AbortWithStatusJSON(http.StatusForbidden, gin.H{"detail":"Project client header required"}); return
        }
        if token == "" {c.AbortWithStatusJSON(http.StatusServiceUnavailable, gin.H{"detail":"Project integration is not configured"}); return}
        if !owner(c) {c.AbortWithStatusJSON(http.StatusUnauthorized, gin.H{"detail":"Local project owner session required"}); return}
        if c.Request.Method == http.MethodPost && c.Request.URL.Path == "/studio/api/native-sync" {
            syncProxy.ServeHTTP(c.Writer, c.Request)
        } else {
            proxy.ServeHTTP(c.Writer, c.Request)
        }
        c.Abort()
    }
}
