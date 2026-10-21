# Единый Dockerfile для всех сервисов: выбор бинарника через --build-arg SERVICE=<api|suite|graph|runner|web>.
# Контекст сборки — корень репозитория (нужны backend/ и frontend/).
FROM golang:1.26-alpine AS build
ARG SERVICE
WORKDIR /src
COPY backend/go.mod backend/go.sum ./
RUN go mod download
COPY backend/ .
RUN CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /out/service ./cmd/${SERVICE}

# Distroless: без shell и пакетного менеджера.
FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /out/service /service
# Фронтенд нужен только web, но копия лёгкая и одинакова для всех образов.
COPY frontend/ /static/
ENV STATIC_DIR=/static
USER nonroot:nonroot
EXPOSE 8080 8081 8082
ENTRYPOINT ["/service"]
