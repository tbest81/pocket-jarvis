module pocket-jarvis/call

go 1.26.0

require (
	github.com/ncruces/go-sqlite3 v0.30.0
	github.com/purpshell/meowcaller v0.0.0
	github.com/rs/zerolog v1.35.1
	google.golang.org/protobuf v1.36.12
	rsc.io/qr v0.2.0
)

// build.sh fetches it at the commit below, checked by Go's own checksum database, and puts the original library under it
replace github.com/purpshell/meowcaller => ./meowcaller
