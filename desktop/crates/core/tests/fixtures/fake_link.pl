#!/usr/bin/perl
# Fake postlab.link: records every command, answers `open` with the port asked for (or the next one
# from 45001). Everybody in `peers` is there, except the Macs whose ID starts with ffffffff, and says
# what's in the file $FAKE_ARGS_FILE.state, if there is one. Whatever is in $FAKE_ARGS_FILE.link-say
# is printed, and the file is then deleted. Ends when stdin closes.
# FAKE_LINK_STUCK=1 never says it sleeps. FAKE_LINK_FAIL=1 exits 1 at once. FAKE_LINK_TAKEN=<port> answers link_error for that port.
use strict;
my $file = $ENV{FAKE_ARGS_FILE};
sub add { my ($to, $text) = @_; open(my $out, '>>', "$file.$to") or die; print $out "$text\n"; close $out }
sub take { my ($name) = @_; open(my $in, '<', $name) or return ''; local $/; my $text = <$in>; close $in; $text }
$| = 1;
add('link-starts', 'x');
if ($ENV{FAKE_LINK_FAIL}) { print STDERR "No module named 'iroh'\n"; exit 1 }
add('link-args', "@ARGV");
add('link-identity', take($ARGV[1])) if $ARGV[0] eq '--identity-file';
my ($next, %there, $had) = (45001);
print '{"event":"listening","id":"', '0' x 64, "\"}\n";
sub here {
  my $state = take("$file.state");
  chomp $state;
  for my $id (@_) {
    print qq({"event":"peer","id":"$id","there":true,"kind":"relay","rtt_ms":40}\n);
    print qq({"event":"state","id":"$id","state":$state}\n) if $state;
  }
}
sub answer {
  my ($line) = @_;
  if ($line =~ /"cmd":"peers"/) {
    my %now = map { $_ => 1 } grep { !/^ffffffff/ } $line =~ /([0-9a-f]{64})/g;
    here(grep { !$there{$_} } sort keys %now);
    %there = %now;
    return;
  }
  if ($line =~ /"cmd":"sleep"/) {
    print qq({"event":"peer","id":"$_","there":false}\n) for sort keys %there;
    print qq({"event":"asleep"}\n) unless $ENV{FAKE_LINK_STUCK};
    return;
  }
  if ($line =~ /"cmd":"wake"/) {
    here(sort keys %there);
    return;
  }
  my ($id) = $line =~ /"id":"([0-9a-f]{64})"/ or return;
  if ($line =~ /"cmd":"open"/) {
    my ($port) = $line =~ /"port":(\d+)/;
    if ($port && $port eq $ENV{FAKE_LINK_TAKEN}) {
      print qq({"event":"link_error","id":"$id","message":"port $port: Address already in use"}\n);
      $next = 46001;
      return;
    }
    $port ||= $next++;
    print qq({"event":"link_open","id":"$id","port":$port}\n);
  } elsif ($line =~ /"cmd":"close"/) {
    print qq({"event":"link_closed","id":"$id"}\n);
  }
}
while (1) {
  my $ready = '';
  vec($ready, 0, 1) = 1;
  if (select($ready, undef, undef, 0.02) > 0) {
    sysread(STDIN, $had, 65536, length $had) or exit 0;
    while ($had =~ s/^(.*)\n//) { my $line = $1; add('link', $line); answer($line) }
  }
  if (-e "$file.link-say") { print take("$file.link-say"); unlink "$file.link-say" }
}
