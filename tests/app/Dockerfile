# The smallest thing container-build can build, test and scan (end-to-end.yml).
FROM busybox:1.37@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028
COPY message.txt /message.txt
USER 1000
CMD ["cat", "/message.txt"]
