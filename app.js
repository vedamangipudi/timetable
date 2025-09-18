// static/js/app.js
document.getElementById("btnGenerate").addEventListener("click", async () => {
  const days = document.getElementById("days").value;
  const periods = document.getElementById("periods").value;
  const solver_time = document.getElementById("solver_time").value;
  const teachers = document.getElementById("teachers").files[0];
  const classes = document.getElementById("classes").files[0];
  const subjects = document.getElementById("subjects").files[0];
  const msg = document.getElementById("message");
  msg.textContent = "";

  if (!teachers || !classes || !subjects) {
    msg.textContent = "Please upload all three CSV files.";
    return;
  }

  const fd = new FormData();
  fd.append("days", days);
  fd.append("periods", periods);
  fd.append("solver_time", solver_time);
  fd.append("teachers", teachers);
  fd.append("classes", classes);
  fd.append("subjects", subjects);

  msg.style.color = "#000";
  msg.textContent = "Generating... (may take a few seconds)";
  try {
    const resp = await fetch("/generate", { method: "POST", body: fd });
    if (!resp.ok) {
      const err = await resp.json();
      msg.style.color = "#a00";
      msg.textContent = err.error || "Server error";
      return;
    }
    const data = await resp.json();
    msg.style.color = "#080";
    msg.textContent = "Timetable generated successfully!";
    renderSchedule(data);
  } catch (e) {
    msg.style.color = "#a00";
    msg.textContent = "Network or server error: " + e.message;
  }
});

function renderSchedule(data) {
  const target = document.getElementById("resultArea");
  target.innerHTML = "";
  const days = data.days;
  const periods = data.periods;
  const schedule = data.schedule;
  for (const className in schedule) {
    const title = document.createElement("div");
    title.className = "class-title";
    title.textContent = className;
    target.appendChild(title);

    const table = document.createElement("table");
    const thead = document.createElement("thead");
    const trh = document.createElement("tr");
    const thEmpty = document.createElement("th");
    thEmpty.textContent = "Day\\Period";
    trh.appendChild(thEmpty);
    for (let p = 0; p < periods; p++) {
      const th = document.createElement("th");
      th.textContent = "P" + (p + 1);
      trh.appendChild(th);
    }
    thead.appendChild(trh);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    for (let d = 0; d < days; d++) {
      const tr = document.createElement("tr");
      const tdDay = document.createElement("td");
      tdDay.textContent = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"][d] || ("Day" + (d+1));
      tr.appendChild(tdDay);
      for (let p = 0; p < periods; p++) {
        const td = document.createElement("td");
        const cell = schedule[className][d][p];
        if (!cell || !cell.subject) {
          td.textContent = "-";
        } else {
          td.innerHTML = `<div style="font-weight:600">${cell.subject}</div><div style="font-size:90%">${cell.teacher}</div>`;
        }
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    target.appendChild(table);

    // download CSV button for this class
    const dlBtn = document.createElement("button");
    dlBtn.textContent = "Download CSV for " + className;
    dlBtn.style.marginBottom = "8px";
    dlBtn.onclick = () => downloadClassCSV(className, schedule[className], days, periods);
    target.appendChild(dlBtn);
  }
}

function downloadClassCSV(className, grid, days, periods) {
  const rows = [["Day","Period","Subject","Teacher"]];
  for (let d = 0; d < days; d++) {
    for (let p = 0; p < periods; p++) {
      const cell = grid[d][p];
      rows.push([["Mon","Tue","Wed","Thu","Fri","Sat","Sun"][d] || "Day"+(d+1), "P"+(p+1), cell.subject || "", cell.teacher || ""]);
    }
  }
  const csv = rows.map(r => r.map(cell => `"${(cell||"").toString().replace(/"/g,'""')}"`).join(",")).join("\n");
  const blob = new Blob([csv], { type: "text/csv" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${className.replace(/\s+/g,'_')}_timetable.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

// sample CSV download helper (fills sample files)
document.getElementById("btnSample").addEventListener("click", () => {
  const sampleTeachers = `id,name,subjects,availability
T1,Alice,MATH;ENG,Mon1;Mon2;Tue1;Wed1;Thu1;Fri1
T2,Bob,ENG,Mon1;Mon2;Tue2;Wed2;Thu2;Fri2
T3,Carol,SCIENCE,
T4,David,MATH;SCIENCE,Mon1;Mon3;Tue3;Wed3;Thu3;Fri3
`;
  const sampleClasses = `id,name
C1,Grade1A
C2,Grade1B
`;
  const sampleSubjects = `class_id,subject_code,subject_name,periods_per_week,possible_teachers
C1,MATH,Mathematics,5,T1;T4
C1,ENG,English,4,T2
C1,SCI,Science,3,T3
C2,MATH,Mathematics,5,
C2,ENG,English,4,
C2,SCI,Science,3,T3
`;
  downloadText("teachers_sample.csv", sampleTeachers);
  downloadText("classes_sample.csv", sampleClasses);
  downloadText("subjects_sample.csv", sampleSubjects);
  alert("Three sample CSVs downloaded. Upload them to the form and click Generate.");
});

function downloadText(filename, content) {
  const blob = new Blob([content], { type: "text/csv" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
