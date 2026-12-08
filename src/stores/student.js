import { defineStore } from 'pinia'
import { api } from '../services/api'
import {
  cgpa, completed, courseList, currentCourses, currentTermLabel, currentTermNumber,
  isPass, milestones, nextMilestone, risk, termSummaries,
} from '../utils/progress'
import { predict } from '../utils/predict'
import { COURSES } from '../data/courses'
import { FAIL_GRADE, GRADE_POINTS, LEVEL_RULES } from '../data/rules'

// The signed-in student's record (GET /api/me/student, loaded by services/loader.js)
// and everything worked out from it.
export const useStudentStore = defineStore('student', {
  state: () => ({ student: null }),
  getters: {
    rule() { return LEVEL_RULES[this.student.level] },
    termNumber() { return currentTermNumber(this.student) },
    termLabel() { return currentTermLabel(this.student) },
    cgpa() { return cgpa(this.student) },
    done() { return completed(this.student) },
    courses() { return courseList(this.student) },
    current() { return currentCourses(this.student) },
    terms() { return termSummaries(this.student) },
    // For the CGPA chart: completed terms keep their real CGPA; the term in progress
    // gets a projected CGPA (passed courses so far plus each current course at its
    // predicted grade) and is marked `projected`.
    chartTerms() {
      const s = this.student
      const passed = s.attempts.filter(isPass)
      return this.terms.map((t, i) => {
        if (!t.inProgress) return t
        const projected = t.attempts
          .filter((a) => a.inProgress)
          .map((a) => ({ courseId: a.courseId, grade: predict(s, a.courseId, a)?.grade }))
          .filter((a) => a.grade && a.grade !== FAIL_GRADE)
        const upTo = [...passed.filter((a) => s.terms.indexOf(a.term) <= i), ...projected]
        const credits = upTo.reduce((n, a) => n + COURSES[a.courseId].credits, 0)
        if (!credits) return t
        const points = upTo.reduce((n, a) => n + COURSES[a.courseId].credits * GRADE_POINTS[a.grade], 0)
        return { ...t, cgpaAfter: Math.round((points / credits) * 100) / 100, projected: true }
      })
    },
    milestones() { return milestones(this.student) },
    nextMilestone() { return nextMilestone(this.student) },
    risk() { return risk(this.student) },
  },
  actions: {
    async load() {
      this.apply((await api.fresh('/me/student')).data)
    },
    apply(student) {
      this.student = student
    },
    clear() {
      this.student = null
    },
  },
})
