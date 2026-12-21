FROM mcr.microsoft.com/dotnet/sdk:10.0 AS restore
WORKDIR /app
COPY src/VoteWorker/VoteWorker.csproj src/VoteWorker/
RUN dotnet restore src/VoteWorker/VoteWorker.csproj
FROM restore AS publish
WORKDIR /app
COPY src/ ./src
RUN dotnet publish src/VoteWorker/VoteWorker.csproj -c Release --no-restore -o /app/publish
FROM mcr.microsoft.com/dotnet/aspnet:10.0 AS deploy
WORKDIR /app
#RUN addgroup -S app && adduser -S -G app app
USER app
COPY --from=publish /app/publish ./
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 CMD ["dotnet", "VoteWorker.dll", "--healthcheck"]
ENTRYPOINT ["dotnet", "VoteWorker.dll"]