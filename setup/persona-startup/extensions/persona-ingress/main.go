package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/netip"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"
)

const maxConnections = 64

func main() {
	listen := flag.String("listen", "127.0.0.1:18764", "IPv4 address and port to listen on")
	upstream := flag.String("upstream", "127.0.0.1:28662", "local Persona TLS listener")
	allow := flag.String("allow", "", "comma-separated permitted client IPv4 CIDRs")
	flag.Parse()

	if err := run(*listen, *upstream, *allow); err != nil {
		log.Fatal(err)
	}
}

func run(listen, upstream, allow string) error {
	bind, err := netip.ParseAddrPort(listen)
	if err != nil || !bind.Addr().Is4() || bind.Addr().IsUnspecified() || bind.Port() == 0 {
		return errors.New("listen must be a specific IPv4 address and nonzero port")
	}
	target, err := netip.ParseAddrPort(upstream)
	if err != nil || !target.Addr().Is4() || !target.Addr().IsLoopback() || target.Port() == 0 {
		return errors.New("upstream must be a local IPv4 loopback address and nonzero port")
	}
	if bind == target {
		return errors.New("listen and upstream must differ")
	}
	var allowed []netip.Prefix
	for _, value := range strings.Split(allow, ",") {
		prefix, err := netip.ParsePrefix(strings.TrimSpace(value))
		if err != nil || !prefix.Addr().Is4() || prefix.Bits() == 0 {
			return fmt.Errorf("invalid client allowlist entry %q", value)
		}
		allowed = append(allowed, prefix.Masked())
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	listener, err := net.ListenTCP("tcp4", net.TCPAddrFromAddrPort(bind))
	if err != nil {
		return err
	}
	defer listener.Close()
	context.AfterFunc(ctx, func() { listener.Close() })
	log.Printf("Listening on %s and forwarding TLS to %s", bind, target)

	slots := make(chan struct{}, maxConnections)
	for {
		client, err := listener.AcceptTCP()
		if err != nil {
			if ctx.Err() != nil {
				return nil
			}
			return err
		}
		source := client.RemoteAddr().(*net.TCPAddr).AddrPort().Addr().Unmap()
		permitted := false
		for _, prefix := range allowed {
			if prefix.Contains(source) {
				permitted = true
				break
			}
		}
		if !permitted {
			client.Close()
			continue
		}
		select {
		case slots <- struct{}{}:
			go func(client *net.TCPConn) {
				defer func() { <-slots }()
				if err := forward(ctx, client, target); err != nil && ctx.Err() == nil {
					log.Printf("Upstream connection failed: %v", err)
				}
			}(client)
		default:
			client.Close()
		}
	}
}

func forward(ctx context.Context, client *net.TCPConn, target netip.AddrPort) error {
	defer client.Close()
	dialer := net.Dialer{Timeout: 5 * time.Second}
	connection, err := dialer.DialContext(ctx, "tcp4", target.String())
	if err != nil {
		return err
	}
	backend := connection.(*net.TCPConn)
	defer backend.Close()
	stop := context.AfterFunc(ctx, func() {
		client.Close()
		backend.Close()
	})
	defer stop()

	source := client.RemoteAddr().(*net.TCPAddr).AddrPort()
	destination := client.LocalAddr().(*net.TCPAddr).AddrPort()
	backend.SetWriteDeadline(time.Now().Add(5 * time.Second))
	_, err = fmt.Fprintf(backend, "PROXY TCP4 %s %s %d %d\r\n",
		source.Addr().Unmap(), destination.Addr().Unmap(), source.Port(), destination.Port())
	if err != nil {
		return err
	}
	backend.SetWriteDeadline(time.Time{})

	uploadDone := make(chan struct{})
	go func() {
		if _, err := io.Copy(backend, client); err != nil {
			backend.Close()
		} else {
			backend.CloseWrite()
		}
		close(uploadDone)
	}()
	_, err = io.Copy(client, backend)
	client.Close()
	backend.Close()
	<-uploadDone
	return err
}
