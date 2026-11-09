CREATE TABLE TELEMETRY (
  id            INT  primary key GENERATED ALWAYS AS IDENTITY,
  drone_id      VARCHAR(100) NOT NULL,
  created_at 	TIME DEFAULT CURRENT_TIME,
  created_on 	DATE DEFAULT CURRENT_DATE,
  data		json NOT NULL
);
