#!/bin/bash
#!/usr/bin/env bash
set -Eeuo pipefail

kafka-configs --bootstrap-server localhost:9094 \
  --alter --entity-type users --entity-name vote-service \
  --add-config "SCRAM-SHA-512=[password=$(cat /run/secrets/kafka_vote_password)]"

kafka-configs --bootstrap-server localhost:9094 \
  --alter --entity-type users --entity-name worker-service \
  --add-config "SCRAM-SHA-512=[password=$(cat /run/secrets/kafka_worker_password)]"


for topic in auth.events vote.events admin.audit; do
  kafka-topics --bootstrap-server localhost:9094  --create --if-not-exists --topic "$topic" --partitions 3 --replication-factor 1


  kafka-acls --bootstrap-server localhost:9094 --topic "$topic" --allow-principal User:vote-service  --producer --add


  kafka-acls --bootstrap-server localhost:9094 --topic "$topic" --allow-principal User:worker-service  --consumer --add --group "*"
done


kafka-acls --bootstrap-server localhost:9094 --list