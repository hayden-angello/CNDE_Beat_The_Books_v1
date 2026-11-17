"""The live side: a service that captures two streams as they arrive and lands them in Cloud Storage.

  Bluesky Jetstream   every public post on the network, as a WebSocket stream
  Kalshi              a quote for every open NFL market, polled every 15 seconds

It runs on Cloud Run with one always-on instance (cloud/deploy.sh capture) and writes small
gzip parts with a manifest beside each, so the rate and volume of the streams can be measured
without reading the data. The same command runs on a laptop with a local folder as the sink.
Nothing here imports pandas or the model: the image is a few megabytes of dependencies.
"""
